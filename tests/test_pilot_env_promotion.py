"""A343 focused synthetic tests: pilot environment-promotion approval backend.

Disposable SQLite + injected clock + synthetic actors/checklists only; no actual
deployment, cloud/DNS/provider, network, email or external calls. Covers the
sandbox->staging->production allowlist / adjacent-forward/no-bypass rule,
required checklist attestations, two-person approval separation, stale-request
expiry, strict tenant isolation, append-only audit history and secret-free
errors for ``corridor_lifeline/pilot_env_promotion.py``.
"""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_env_promotion as pep

UTC = timezone.utc
TENANT_A = 'ten_a343'
TENANT_B = 'ten_b343'
REQUESTER = 'synthetic-a343-requester@example.invalid'
APPROVER = 'synthetic-a343-approver@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A343-SECRET-MARKER-9f3a'
SECRET_TEXT = f'password={SECRET_MARKER}'
CHECKLIST = {key: True for key in pep.REQUIRED_CHECKLIST}
_DEFAULT = object()


class EnvironmentPromotionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'env-promotion.sqlite3'
        self.counter = [0]

        def next_id(prefix):
            self.counter[0] += 1
            return prefix + format(self.counter[0], '024x')

        self.id_generator = next_id
        self.clock = [datetime(2026, 7, 1, 12, 0, tzinfo=UTC)]
        self.store = pep.PilotEnvironmentPromotionStore(
            self.path, now=lambda: self.clock[0],
            id_generator=self.id_generator)
        self.addCleanup(self.store.close)

    def submit(self, tenant=TENANT_A, *,
               source='sandbox', target='staging',
               checklist=_DEFAULT, requested_by=REQUESTER,
               expires_in_seconds=None, now=None):
        if checklist is _DEFAULT:
            checklist = dict(CHECKLIST)
        return self.store.submit_request(
            tenant, source_environment=source, target_environment=target,
            checklist=checklist, requested_by=requested_by,
            expires_in_seconds=expires_in_seconds, now=now)

    def test_environment_allowlist_adjacent_forward_promotions_and_bypass(self):
        self.assertEqual(
            pep.validate_promotion_transition('sandbox', 'staging'),
            ('sandbox', 'staging'))
        self.assertEqual(
            pep.validate_promotion_transition(' STAGING ', 'PRODUCTION'),
            ('staging', 'production'))
        for source, target, message in [
            ('sandbox', 'sandbox', 'must differ'),
            ('staging', 'staging', 'must differ'),
            ('production', 'production', 'must differ'),
            ('staging', 'sandbox', 'cannot downgrade'),
            ('production', 'staging', 'cannot downgrade'),
            ('production', 'sandbox', 'cannot downgrade'),
            ('sandbox', 'production', 'next environment in order'),
        ]:
            with self.subTest(source=source, target=target):
                with self.assertRaises(pep.EnvPromotionValidationError) as caught:
                    pep.validate_promotion_transition(source, target)
                self.assertIn(message, str(caught.exception))
        for source, target in [
            ('prod', 'production'), ('development', 'staging'),
            ('production', 'prod'), ('', 'staging'), (None, 'staging'),
            ('sandbox', 123), ('sandbox', SECRET_TEXT),
        ]:
            with self.subTest(source=source, target=target):
                with self.assertRaises(pep.EnvPromotionValidationError) as caught:
                    pep.validate_promotion_transition(source, target)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        first = self.submit(source='sandbox', target='staging')
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['request_id'], 'prm_' + '0' * 23 + '1')
        self.assertEqual(first['source_environment'], 'sandbox')
        self.assertEqual(first['target_environment'], 'staging')
        self.assertEqual(first['checklist'], CHECKLIST)
        self.assertEqual(first['attested_by'], REQUESTER)
        self.assertEqual(first['attested_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(first['requested_by'], REQUESTER)
        self.assertEqual(first['requested_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(first['expires_at'], '2026-07-02T12:00:00+00:00')
        self.assertEqual(first['status'], 'pending')
        self.assertTrue(first['is_pending'])
        self.assertFalse(first['is_expired'])
        self.assertFalse(first['is_approved'])
        self.assertFalse(first['is_denied'])
        self.assertIsNone(first['decided_by'])
        self.assertIsNone(first['decided_at'])
        self.assertIsNone(first['decision_reason'])
        self.assertFalse(first['deployment_performed'])
        self.assertEqual(first['external_calls'], 0)
        self.assertEqual(len(first['audit_events']), 1)
        event = first['audit_events'][0]
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['request_id'], first['request_id'])
        self.assertEqual(event['action'], 'proposed')
        self.assertEqual(event['actor'], REQUESTER)
        self.assertEqual(event['at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(event['detail'], {
            'source_environment': 'sandbox',
            'target_environment': 'staging',
            'checklist': list(pep.REQUIRED_CHECKLIST),
            'expires_at': '2026-07-02T12:00:00+00:00',
        })
        self.assertEqual(self.store.get_request(TENANT_A, first['request_id']),
                         first)

        second = self.submit(source='staging', target='production',
                             expires_in_seconds=3600,
                             now='2026-07-01T13:00:00Z')
        self.assertEqual(second['source_environment'], 'staging')
        self.assertEqual(second['target_environment'], 'production')
        self.assertEqual(second['expires_at'], '2026-07-01T14:00:00+00:00')
        self.assertEqual(len(self.store.list_events(TENANT_A)), 2)
        # Rejected transitions never create records/events.
        for source, target in [('sandbox', 'production'),
                               ('production', 'staging'),
                               ('sandbox', 'sandbox'),
                               ('prod', 'production')]:
            with self.assertRaises(pep.EnvPromotionValidationError):
                self.submit(source=source, target=target)
        self.assertEqual(len(self.store.list_requests(TENANT_A)), 2)
        self.assertEqual(len(self.store.list_events(TENANT_A)), 2)

    def test_required_checklist_attestations_and_validation_errors(self):
        missing = dict(CHECKLIST)
        missing.pop(pep.REQUIRED_CHECKLIST[0])
        false_item = dict(CHECKLIST)
        false_item[pep.REQUIRED_CHECKLIST[1]] = False
        unknown = dict(CHECKLIST)
        unknown[f'unknown_{SECRET_MARKER}'] = True
        bad_cases = [
            ('missing', missing, 'must be provided'),
            ('false', false_item, 'must be true'),
            ('non_bool_true', {**CHECKLIST, pep.REQUIRED_CHECKLIST[0]: 1},
             'boolean true'),
            ('non_bool_str', {**CHECKLIST, pep.REQUIRED_CHECKLIST[0]: 'yes'},
             'boolean true'),
            ('unknown', unknown, 'Unknown checklist attestation'),
            ('none', None, 'checklist must be an object'),
            ('list', list(CHECKLIST), 'checklist must be an object'),
            ('str', 'all-yes', 'checklist must be an object'),
        ]
        for label, checklist, fragment in bad_cases:
            with self.subTest(label=label):
                with self.assertRaises(pep.EnvPromotionValidationError) as caught:
                    self.submit(checklist=checklist)
                self.assertIn(fragment, str(caught.exception))
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.list_requests(TENANT_A), [])

        good = self.submit()
        self.assertEqual(good['checklist'], CHECKLIST)
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           'a' * 201, 123):
            with self.assertRaises(pep.EnvPromotionValidationError):
                self.submit(tenant=bad_tenant)
        for bad_requester in ('', '  ', 'x' * 255, 'bad\nactor',
                              SECRET_TEXT, 123):
            with self.subTest(bad_requester=bad_requester):
                with self.assertRaises(pep.EnvPromotionValidationError) as caught:
                    self.submit(requested_by=bad_requester)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_expiry in (0, -1, True, 1.5, '60',
                           pep.MAX_EXPIRY_SECONDS + 1):
            with self.subTest(bad_expiry=bad_expiry):
                with self.assertRaises(pep.EnvPromotionValidationError):
                    self.submit(expires_in_seconds=bad_expiry)
        with self.assertRaises(pep.EnvPromotionValidationError):
            pep.PilotEnvironmentPromotionStore(
                ':memory:', default_expiry_seconds=0)
        with self.assertRaises(pep.EnvPromotionValidationError):
            pep.PilotEnvironmentPromotionStore(
                ':memory:', default_expiry_seconds=pep.MAX_EXPIRY_SECONDS + 1)
        with self.assertRaises(pep.EnvPromotionValidationError):
            pep.PilotEnvironmentPromotionStore(':memory:', now='bad')
        with self.assertRaises(pep.EnvPromotionValidationError):
            pep.PilotEnvironmentPromotionStore(
                ':memory:', id_generator='bad')
        bad_generator = pep.PilotEnvironmentPromotionStore(
            ':memory:', id_generator=lambda prefix: 123)
        self.addCleanup(bad_generator.close)
        with self.assertRaises(pep.EnvPromotionValidationError) as caught:
            bad_generator.submit_request(
                TENANT_A, source_environment='sandbox',
                target_environment='staging', checklist=CHECKLIST,
                requested_by=REQUESTER)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        raising_generator = pep.PilotEnvironmentPromotionStore(
            ':memory:', id_generator=lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(raising_generator.close)
        with self.assertRaises(pep.EnvPromotionValidationError) as caught:
            raising_generator.submit_request(
                TENANT_A, source_environment='sandbox',
                target_environment='staging', checklist=CHECKLIST,
                requested_by=REQUESTER)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        bad_clocks = [
            lambda: datetime(2026, 7, 1),
            lambda: 'not-a-date',
            lambda: True,
            lambda: float('nan'),
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ]
        for clock in bad_clocks:
            store = pep.PilotEnvironmentPromotionStore(':memory:', now=clock)
            self.addCleanup(store.close)
            with self.assertRaises(pep.EnvPromotionValidationError) as caught:
                store.submit_request(
                    TENANT_A, source_environment='sandbox',
                    target_environment='staging', checklist=CHECKLIST,
                    requested_by=REQUESTER)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_path = Path(self.tmp.name) / 'not-a-db-file'
        bad_path.mkdir()
        with self.assertRaises(pep.EnvPromotionStorageError) as caught:
            pep.PilotEnvironmentPromotionStore(bad_path).close()
        self.assertEqual(str(caught.exception), 'Promotion storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = pep.PilotEnvironmentPromotionStore(
            ':memory:', now=lambda: datetime(2026, 7, 1, tzinfo=UTC))
        closed.close()
        with self.assertRaises(pep.EnvPromotionStorageError):
            closed.get_request(TENANT_A, good['request_id'])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_two_person_approval_separation_and_decision_finality(self):
        request = self.submit()
        request_id = request['request_id']
        self.assertEqual(self.store.get_request(
            TENANT_A, request_id)['status'], 'pending')
        for approver in (REQUESTER, REQUESTER.upper(),
                         f'  {REQUESTER}  ', REQUESTER.swapcase()):
            with self.subTest(approver=approver):
                with self.assertRaises(pep.EnvPromotionSeparationError) as caught:
                    self.store.approve_request(
                        TENANT_A, request_id, approver=approver,
                        now='2026-07-01T12:05:00Z')
                self.assertEqual(
                    str(caught.exception),
                    'Requester cannot approve their own promotion request')
                self.assertEqual(caught.exception.status, 409)
        with self.assertRaises(pep.EnvPromotionSeparationError) as caught:
            self.store.deny_request(
                TENANT_A, request_id, approver=REQUESTER.swapcase(),
                reason='Self denial', now='2026-07-01T12:05:00Z')
        self.assertEqual(str(caught.exception),
                         'Requester cannot deny their own promotion request')
        unchanged = self.store.get_request(TENANT_A, request_id)
        self.assertEqual(unchanged['status'], 'pending')
        self.assertEqual(len(unchanged['audit_events']), 1)

        approved = self.store.approve_request(
            TENANT_A, request_id, approver='  SYNTHETIC-A343-APPROVER@EXAMPLE.INVALID  ',
            now='2026-07-01T12:10:00Z')
        self.assertEqual(approved['status'], 'approved')
        self.assertTrue(approved['is_approved'])
        self.assertFalse(approved['is_pending'])
        self.assertEqual(approved['decided_by'],
                         'SYNTHETIC-A343-APPROVER@EXAMPLE.INVALID')
        self.assertEqual(approved['decided_at'],
                         '2026-07-01T12:10:00+00:00')
        self.assertIsNone(approved['decision_reason'])
        self.assertFalse(approved['deployment_performed'])
        self.assertEqual(approved['external_calls'], 0)
        self.assertEqual(
            [e['action'] for e in approved['audit_events']],
            ['proposed', 'approved'])
        self.assertEqual(approved['audit_events'][1]['actor'],
                         'SYNTHETIC-A343-APPROVER@EXAMPLE.INVALID')
        self.assertEqual(approved['audit_events'][1]['at'],
                         '2026-07-01T12:10:00+00:00')
        self.assertEqual(approved['audit_events'][1]['detail'], {
            'source_environment': 'sandbox',
            'target_environment': 'staging',
        })
        for action in (
            lambda: self.store.approve_request(
                TENANT_A, request_id, approver=APPROVER,
                now='2026-07-01T12:11:00Z'),
            lambda: self.store.deny_request(
                TENANT_A, request_id, approver=APPROVER,
                reason='Too late', now='2026-07-01T12:11:00Z'),
        ):
            with self.assertRaises(pep.EnvPromotionConflictError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Promotion request is not pending')
        self.assertEqual(len(self.store.get_request(
            TENANT_A, request_id)['audit_events']), 2)

        # Pending request denied by a distinct actor has final denied state.
        deny_request = self.submit(source='staging', target='production')
        denied = self.store.deny_request(
            TENANT_A, deny_request['request_id'], approver=APPROVER,
            reason='Synthetic staging rehearsal incomplete',
            now='2026-07-01T12:20:00Z')
        self.assertEqual(denied['status'], 'denied')
        self.assertTrue(denied['is_denied'])
        self.assertEqual(denied['decided_by'], APPROVER)
        self.assertEqual(denied['decision_reason'],
                         'Synthetic staging rehearsal incomplete')
        self.assertEqual([e['action'] for e in denied['audit_events']],
                         ['proposed', 'denied'])
        self.assertEqual(denied['audit_events'][1]['detail'], {
            'reason': 'Synthetic staging rehearsal incomplete',
            'source_environment': 'staging',
            'target_environment': 'production',
        })
        with self.assertRaises(pep.EnvPromotionConflictError):
            self.store.approve_request(
                TENANT_A, deny_request['request_id'], approver=APPROVER)
        with self.assertRaises(pep.EnvPromotionConflictError):
            self.store.deny_request(
                TENANT_A, deny_request['request_id'], approver=APPROVER,
                reason='Again')
        for bad_approver in ('', 'bad\nactor', SECRET_TEXT, 123):
            with self.assertRaises(pep.EnvPromotionValidationError) as caught:
                self.store.approve_request(
                    TENANT_A, request_id, approver=bad_approver)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_reason in ('', 'bad\nreason', SECRET_TEXT, 'r' * 501, 123):
            with self.assertRaises(pep.EnvPromotionValidationError) as caught:
                self.store.deny_request(
                    TENANT_A, deny_request['request_id'], approver=APPROVER,
                    reason=bad_reason)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_expiry_of_stale_approval_requests_with_injected_clock(self):
        request = self.submit(expires_in_seconds=60)
        request_id = request['request_id']
        self.assertEqual(request['expires_at'], '2026-07-01T12:01:00+00:00')
        self.assertEqual(
            self.store.get_request(
                TENANT_A, request_id, now='2026-07-01T12:00:59Z')['status'],
            'pending')
        with self.assertRaises(pep.EnvPromotionExpiredError) as caught:
            self.store.approve_request(
                TENANT_A, request_id, approver=APPROVER,
                now='2026-07-01T12:01:00Z')
        self.assertEqual(str(caught.exception),
                         'Promotion approval request has expired')
        with self.assertRaises(pep.EnvPromotionExpiredError) as caught:
            self.store.deny_request(
                TENANT_A, request_id, approver=APPROVER, reason='Expired',
                now='2026-07-01T12:02:00Z')
        self.assertEqual(str(caught.exception),
                         'Promotion approval request has expired')
        expired = self.store.get_request(
            TENANT_A, request_id, now='2026-07-01T12:01:00Z')
        self.assertEqual(expired['status'], 'expired')
        self.assertTrue(expired['is_expired'])
        self.assertFalse(expired['is_pending'])
        self.assertEqual(len(expired['audit_events']), 1)

        # Injected clock drives status without explicit now; explicit now wins.
        self.clock[0] = datetime(2026, 7, 1, 12, 0, 59, tzinfo=UTC)
        self.assertEqual(
            self.store.get_request(TENANT_A, request_id)['status'], 'pending')
        self.clock[0] = datetime(2026, 7, 1, 12, 1, 0, tzinfo=UTC)
        self.assertEqual(
            self.store.get_request(TENANT_A, request_id)['status'], 'expired')
        self.assertEqual(
            self.store.get_request(
                TENANT_A, request_id, now='2026-07-01T12:00:00Z')['status'],
            'pending')
        self.assertEqual(
            [item['request_id'] for item in
             self.store.list_requests(TENANT_A, status='expired')],
            [request_id])
        self.assertEqual(
            self.store.list_requests(TENANT_A, status='pending'), [])

        # Another request approved one second before expiry remains approved.
        self.clock[0] = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
        second = self.submit(expires_in_seconds=60)
        approved = self.store.approve_request(
            TENANT_A, second['request_id'], approver=APPROVER,
            now='2026-07-01T12:00:59Z')
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(
            self.store.get_request(
                TENANT_A, second['request_id'],
                now='2026-07-02T00:00:00Z')['status'], 'approved')
        self.clock[0] = datetime(2026, 7, 1, 12, 1, tzinfo=UTC)
        self.assertEqual(
            [item['request_id'] for item in
             self.store.list_requests(TENANT_A, status='approved')],
            [second['request_id']])
        self.assertEqual(
            [item['request_id'] for item in
             self.store.list_requests(TENANT_A, status='expired')],
            [request_id])
        self.assertEqual(
            self.store.list_requests(TENANT_A, status='pending'), [])

    def test_tenant_isolation_append_only_history_and_persistence(self):
        # Same request id can exist independently under two tenants.
        ids = [('prm_' + 'a' * 24), ('prm_' + 'a' * 24), ('prm_' + 'b' * 24)]
        iterator = iter(ids)
        store2 = pep.PilotEnvironmentPromotionStore(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda prefix: next(iterator))
        self.addCleanup(store2.close)
        a_request = store2.submit_request(
            TENANT_A, source_environment='sandbox',
            target_environment='staging', checklist=CHECKLIST,
            requested_by=REQUESTER)
        b_request = store2.submit_request(
            TENANT_B, source_environment='staging',
            target_environment='production', checklist=CHECKLIST,
            requested_by='synthetic-b343-requester@example.invalid')
        self.assertEqual(a_request['request_id'], b_request['request_id'])
        self.assertEqual(a_request['tenant_id'], TENANT_A)
        self.assertEqual(b_request['tenant_id'], TENANT_B)
        self.assertEqual(a_request['source_environment'], 'sandbox')
        self.assertEqual(b_request['target_environment'], 'production')
        self.assertEqual(store2.get_request(TENANT_A, 'prm_' + 'f' * 24), None)
        self.assertEqual(store2.list_requests(TENANT_B),
                         [store2.get_request(TENANT_B, b_request['request_id'])])
        self.assertEqual(store2.list_requests(TENANT_A),
                         [store2.get_request(TENANT_A, a_request['request_id'])])
        self.assertEqual(store2.list_requests(TENANT_A, source_environment='staging'), [])
        self.assertEqual(
            len(store2.list_requests(TENANT_A, target_environment='staging')), 1)
        self.assertEqual(len(store2.list_events(TENANT_A)), 1)
        self.assertEqual(len(store2.list_events(TENANT_B)), 1)

        # Foreign and missing ids are indistinguishable generic not-found.
        for tenant, request_id in ((TENANT_B, 'prm_' + 'b' * 24),
                                   (TENANT_A, 'prm_' + 'f' * 24)):
            with self.assertRaises(pep.EnvPromotionNotFoundError) as caught:
                store2.approve_request(
                    tenant, request_id, approver=APPROVER)
            self.assertEqual(str(caught.exception), 'Promotion request not found')
            with self.assertRaises(pep.EnvPromotionNotFoundError) as caught:
                store2.deny_request(
                    tenant, request_id, approver=APPROVER, reason='Missing')
            self.assertEqual(str(caught.exception), 'Promotion request not found')
        self.assertEqual(store2.get_request(TENANT_B, b_request['request_id']),
                         b_request)
        approved_a = store2.approve_request(
            TENANT_A, a_request['request_id'], approver=APPROVER,
            now='2026-07-01T12:05:00Z')
        self.assertEqual(approved_a['status'], 'approved')
        self.assertEqual(store2.get_request(TENANT_B, b_request['request_id']),
                         b_request)
        # Invalid list filters/ids are rejected safely.
        with self.assertRaises(pep.EnvPromotionValidationError):
            store2.list_requests(TENANT_A, status='unknown')
        with self.assertRaises(pep.EnvPromotionValidationError):
            store2.list_requests(TENANT_A, source_environment='prod')
        with self.assertRaises(pep.EnvPromotionValidationError):
            store2.get_request(TENANT_A, 'bad id')
        self.assertEqual(store2.list_requests(TENANT_A)[0],
                         approved_a)
        self.assertEqual(store2.list_requests(TENANT_A, limit=0, offset=0)[0],
                         approved_a)
        self.assertEqual(store2.list_requests(TENANT_A, limit=1, offset=1), [])
        # Third request id from deterministic generator is distinct.
        a_second = store2.submit_request(
            TENANT_A, source_environment='staging',
            target_environment='production', checklist=CHECKLIST,
            requested_by=REQUESTER)
        self.assertEqual(a_second['request_id'], 'prm_' + 'b' * 24)

        # Persistence across reopen.
        before_a = store2.get_request(TENANT_A, a_request['request_id'])
        before_b = store2.get_request(TENANT_B, b_request['request_id'])
        events_a = store2.list_events(TENANT_A)
        store2.close()
        reopened = pep.PilotEnvironmentPromotionStore(
            self.path, now=lambda: datetime(2026, 7, 1, 13, 0, tzinfo=UTC))
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_request(TENANT_A, a_request['request_id']), before_a)
        self.assertEqual(
            reopened.get_request(TENANT_B, b_request['request_id']), before_b)
        self.assertEqual(reopened.list_events(TENANT_A), events_a)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        # Requests retained, identity immutable, legal transitions and events
        # append-only enforced by SQLite triggers.
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pep.REQUESTS_TABLE}')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pep.REQUESTS_TABLE} SET requested_by=? '
                    'WHERE tenant_id=? AND request_id=?',
                    ('tampered', TENANT_A, a_request['request_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pep.REQUESTS_TABLE} SET status=? '
                    'WHERE tenant_id=? AND request_id=?',
                    ('pending', TENANT_A, a_request['request_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pep.EVENTS_TABLE}')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pep.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
        self.assertEqual(
            reopened.get_request(TENANT_A, a_request['request_id']), before_a)
        self.assertEqual(reopened.list_events(TENANT_A), events_a)

    def test_no_deployment_or_external_calls_determinism_and_memory(self):
        marker = Path(self.tmp.name) / 'synthetic-deployment-target.txt'
        marker.write_text('SYNTHETIC-A343-NO-DEPLOY', encoding='utf-8')
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch('smtplib.SMTP',
                   side_effect=AssertionError('no smtp')):
            request = self.submit()
            approved = self.store.approve_request(
                TENANT_A, request['request_id'], approver=APPROVER,
                now='2026-07-01T12:05:00Z')
            second = self.submit(source='staging', target='production')
            denied = self.store.deny_request(
                TENANT_A, second['request_id'], approver=APPROVER,
                reason='Synthetic local denial',
                now='2026-07-01T12:10:00Z')
            self.assertEqual(approved['status'], 'approved')
            self.assertEqual(denied['status'], 'denied')
            for record in (request, approved, second, denied):
                self.assertFalse(record['deployment_performed'])
                self.assertEqual(record['external_calls'], 0)
                json.dumps(record, allow_nan=False)
                blob = json.dumps(record, allow_nan=False)
                self.assertNotIn(SECRET_MARKER, blob)
                self.assertNotIn(self.tmp.name, blob)
            self.assertEqual(
                self.store.get_request(TENANT_A, request['request_id']),
                approved)
            # Repeated read is deterministic.
            self.assertEqual(
                self.store.get_request(TENANT_A, request['request_id']),
                self.store.get_request(TENANT_A, request['request_id']))
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A343-NO-DEPLOY')
        self.assertEqual(
            pep.ENVIRONMENTS, ('sandbox', 'staging', 'production'))
        self.assertEqual(
            pep.ALLOWED_PROMOTIONS,
            (('sandbox', 'staging'), ('staging', 'production')))
        self.assertEqual(pep.REQUIRED_CHECKLIST, (
            'backup_verified', 'monitoring_ready', 'rollback_plan',
            'security_review', 'tests_passed'))

        def fixed_id(prefix):
            return prefix + '9' * 24

        with pep.PilotEnvironmentPromotionStore(
                ':memory:', now=lambda: date(2026, 7, 1),
                id_generator=fixed_id) as one, \
             pep.PilotEnvironmentPromotionStore(
                ':memory:', now=lambda: date(2026, 7, 1),
                id_generator=fixed_id) as two:
            a = one.submit_request(
                TENANT_A, source_environment='sandbox',
                target_environment='staging', checklist=CHECKLIST,
                requested_by=REQUESTER)
            b = two.submit_request(
                TENANT_A, source_environment='sandbox',
                target_environment='staging', checklist=CHECKLIST,
                requested_by=REQUESTER)
            self.assertEqual(a, b)
            a2 = one.approve_request(
                TENANT_A, a['request_id'], approver=APPROVER,
                now='2026-07-01T00:05:00Z')
            b2 = two.approve_request(
                TENANT_A, b['request_id'], approver=APPROVER,
                now='2026-07-01T00:05:00Z')
            self.assertEqual(a2, b2)
            self.assertEqual(a2['requested_at'], '2026-07-01T00:00:00+00:00')
            self.assertEqual(a2['decided_at'], '2026-07-01T00:05:00+00:00')


if __name__ == '__main__':
    unittest.main()
