"""Synthetic tests for tenant chain-of-responsibility party registry (A391).

Temp private SQLite files / in-memory databases, injected deterministic clocks
and synthetic labels only. No real personal data, customer data, secrets,
network, email, provider, deployment, legal advice or external calls. Proves:
- constants/constructor/private storage 0600/0700/context/closed/invalid path/
  alias/max bounds/id collision retry/exhaustion/bad generator/clock forms;
- create validation, exact public fields, all six party roles, secret and
  PII/contact rejection with fixed non-echo errors, actor redaction, honesty
  flags/legal notice, per-tenant cap and append-only created event;
- strict acknowledgement lifecycle pending->acknowledged->revoked with
  revision/actor/timestamp/reason metadata, exact events, illegal/repeat/missing
  failures atomic and no mutation/event;
- list filters/order/pagination/history aliases/action validation;
- strict tenant isolation across records/acknowledge/revoke/list/history and
  independent same labels/ids per tenant;
- persistence/reopen/private permissions/schema no-contact-columns/no-secret
  raw bytes/SQLite retention/immutability/transition/lifecycle/event triggers;
- pure-stdlib/no-external-call import hygiene and no legal-advice claims.
"""
import ast
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_chain_of_responsibility as chain_mod
from corridor_lifeline.pilot_chain_of_responsibility import (
    ChainOfResponsibilityLimitError,
    ChainOfResponsibilityNotFoundError,
    ChainOfResponsibilityRegistry,
    ChainOfResponsibilityRegistryError,
    ChainOfResponsibilitySecretError,
    ChainOfResponsibilityStateError,
    ChainOfResponsibilityStorageError,
    ChainOfResponsibilityStore,
    ChainOfResponsibilityTransitionError,
    ChainOfResponsibilityValidationError,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_RECORDS_PER_TENANT,
    EVENT_ACTIONS,
    HARD_MAX_RECORDS_PER_TENANT,
    ID_ALLOCATION_ATTEMPTS,
    STATEMENT_ONLY_NOTICE,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_ID_LENGTH,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_REASON_CHARS,
    MAX_STATEMENT_CHARS,
    MAX_TENANT_ID_LENGTH,
    PARTY_EVENTS_TABLE,
    PARTY_RECORDS_TABLE,
    PARTY_RECORD_ID_PATTERN,
    PARTY_RECORD_ID_PREFIX,
    PARTY_ROLES,
    REDACTED,
    STATUSES,
    PilotChainOfResponsibilityRegistry,
    PilotChainOfResponsibilityStore,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
SECRET_MARKER = 'SYNTHETIC_A391_SECRET_MARKER_DO_NOT_ECHO'
PUBLIC_FIELDS = {
    'tenant_id', 'party_record_id', 'party_label', 'party_role',
    'responsibility_statement_label', 'status', 'is_pending',
    'is_acknowledged', 'is_revoked', 'revision', 'created_by', 'created_at',
    'updated_by', 'updated_at', 'acknowledged_by', 'acknowledged_at',
    'revoked_by', 'revoked_at', 'revocation_reason', 'labels_only',
    'legal_advice', 'legally_binding', 'statement_only_notice',
    'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'party_record_id', 'action', 'actor', 'at',
    'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


class PilotChainOfResponsibilityRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = [T0]
        self.ids = iter('crp_%024x' % index for index in range(1, 60))
        self.store = PilotChainOfResponsibilityRegistry(
            self.root / 'pilot.sqlite3', now=lambda: self.clock[0],
            id_generator=lambda prefix: next(self.ids))

    def _create(self, tenant='ten_a', *, party='Example Carrier One',
                role='carrier',
                statement='Example responsibility statement alpha',
                actor='admin@example.invalid', at=None, **extra):
        return self.store.create_record(
            tenant, party_label=party, party_role=role,
            responsibility_statement_label=statement, actor=actor, at=at,
            **extra)

    def test_constants_constructor_storage_aliases_context_and_closed(self):
        self.assertEqual(PARTY_RECORD_ID_PREFIX, 'crp_')
        self.assertEqual(PARTY_RECORD_ID_PATTERN, r'^crp_[0-9a-f]{24}$')
        self.assertEqual(PARTY_ROLES, (
            'consignor', 'carrier', 'driver', 'loader', 'receiver',
            'scheduler'))
        self.assertEqual(STATUSES, ('pending', 'acknowledged', 'revoked'))
        self.assertEqual(LEGAL_TRANSITIONS, {
            'pending': ('acknowledged',),
            'acknowledged': ('revoked',),
            'revoked': (),
        })
        self.assertEqual(EVENT_ACTIONS, ('created', 'acknowledged', 'revoked'))
        self.assertEqual(DEFAULT_MAX_RECORDS_PER_TENANT, 500)
        self.assertEqual(HARD_MAX_RECORDS_PER_TENANT, 1000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertIn('not legal advice', STATEMENT_ONLY_NOTICE)
        self.assertIn('not evidence', STATEMENT_ONLY_NOTICE)
        self.assertIs(PilotChainOfResponsibilityStore,
                      PilotChainOfResponsibilityRegistry)
        self.assertIs(ChainOfResponsibilityRegistry,
                      PilotChainOfResponsibilityRegistry)
        self.assertIs(ChainOfResponsibilityStore,
                      PilotChainOfResponsibilityRegistry)

        db_path = self.root / 'nested' / 'chain.sqlite3'
        store = PilotChainOfResponsibilityRegistry(
            db_path, now=lambda: T0, max_records_per_tenant=3)
        try:
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(db_path.parent.stat().st_mode), 0o700)
            record = store.create_record(
                'ten_a', party_label='Example Party', party_role='consignor',
                responsibility_statement_label='Example Statement',
                actor='synthetic@example.invalid')
            self.assertRegex(record['party_record_id'],
                             PARTY_RECORD_ID_PATTERN)
            with sqlite3.connect(db_path) as db:
                names = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                triggers = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({PARTY_RECORDS_TABLE, PARTY_EVENTS_TABLE} <= names)
            self.assertTrue({
                'trg_pilot_chain_resp_no_delete',
                'trg_pilot_chain_resp_immutable',
                'trg_pilot_chain_resp_revoked_terminal',
                'trg_pilot_chain_resp_status_transition',
                'trg_pilot_chain_resp_ack_metadata',
                'trg_pilot_chain_resp_ack_immutable',
                'trg_pilot_chain_resp_events_no_update',
                'trg_pilot_chain_resp_events_no_delete',
            } <= triggers)
        finally:
            store.close()
            store.close()
        with self.assertRaises(ChainOfResponsibilityStorageError) as ctx:
            store.list_records('ten_a')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (503, 'chain_of_responsibility_storage_unavailable'))
        self.assertEqual(
            str(ctx.exception),
            'Chain of responsibility registry storage is closed')

        with PilotChainOfResponsibilityRegistry(
                ':memory:', now=lambda: T0) as memory:
            memory.create_record(
                'ten_a', party_label='Example Party', party_role='loader',
                responsibility_statement_label='Example Statement',
                actor='synthetic@example.invalid')
        with self.assertRaises(ChainOfResponsibilityStorageError):
            memory.list_records('ten_a')

        for bad_max in (0, -1, True, 1001, '5', None):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                PilotChainOfResponsibilityRegistry(
                    ':memory:', max_records_per_tenant=bad_max)
        for bad_now in (1, 'now', True):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                PilotChainOfResponsibilityRegistry(':memory:', now=bad_now)
        for bad_gen in (1, 'gen', True):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                PilotChainOfResponsibilityRegistry(
                    ':memory:', id_generator=bad_gen)
        for bad_path in ('', '   ', self.root):
            with self.assertRaises((ChainOfResponsibilityStorageError,
                                    ChainOfResponsibilityValidationError)):
                PilotChainOfResponsibilityRegistry(bad_path)
        link = self.root / 'link.sqlite3'
        try:
            link.symlink_to(self.root / 'pilot.sqlite3')
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(ChainOfResponsibilityStorageError):
                PilotChainOfResponsibilityRegistry(link)

    def test_create_validation_roles_fields_secret_pii_honesty_and_limit(self):
        created = self._create(at=T0)
        self.assertEqual(set(created), PUBLIC_FIELDS)
        record_id = created['party_record_id']
        self.assertRegex(record_id, re.compile(PARTY_RECORD_ID_PATTERN))
        self.assertEqual(created, {
            'tenant_id': 'ten_a',
            'party_record_id': record_id,
            'party_label': 'Example Carrier One',
            'party_role': 'carrier',
            'responsibility_statement_label':
                'Example responsibility statement alpha',
            'status': 'pending',
            'is_pending': True,
            'is_acknowledged': False,
            'is_revoked': False,
            'revision': 1,
            'created_by': 'admin@example.invalid',
            'created_at': _iso(T0),
            'updated_by': 'admin@example.invalid',
            'updated_at': _iso(T0),
            'acknowledged_by': None,
            'acknowledged_at': None,
            'revoked_by': None,
            'revoked_at': None,
            'revocation_reason': None,
            'labels_only': True,
            'legal_advice': False,
            'legally_binding': False,
            'statement_only_notice': STATEMENT_ONLY_NOTICE,
            'external_calls': 0,
        })
        history = self.store.list_history('ten_a')
        self.assertEqual(history, [{
            'event_id': 1,
            'tenant_id': 'ten_a',
            'party_record_id': record_id,
            'action': 'created',
            'actor': 'admin@example.invalid',
            'at': _iso(T0),
            'detail': {
                'party_label': 'Example Carrier One',
                'party_role': 'carrier',
                'responsibility_statement_label':
                    'Example responsibility statement alpha',
                'status': 'pending',
                'revision': 1,
            },
        }])
        self.assertEqual(set(history[0]), EVENT_FIELDS)

        # Every allowed party role creates a valid pending record.
        for index, role in enumerate(PARTY_ROLES):
            record = self._create(
                tenant=f'ten_role_{index}', party=f'Example Party {index}',
                role=role, statement=f'Example statement {index}')
            self.assertEqual((record['party_role'], record['status'],
                              record['is_pending']),
                             (role, 'pending', True))

        # Validation: unsupported role, blank/oversize labels, secret/PII.
        for bad_role in ('customer', 'broker', '', None, 'Carrier'):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                self._create(role=bad_role)
        for bad_label in ('', '   ', 'bad\x00label',
                          'x' * (MAX_LABEL_CHARS + 1)):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                self._create(party=bad_label)
        for bad_statement in ('', '   ', 'bad\nstatement',
                              'x' * (MAX_STATEMENT_CHARS + 1)):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                self._create(statement=bad_statement)
        for bad_tenant in ('', ' ten', 'ten ', 'te n',
                           't' * (MAX_TENANT_ID_LENGTH + 1)):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                self._create(tenant=bad_tenant)
        for bad_actor in ('', 'bad\x00actor', 'a' * (MAX_ACTOR_CHARS + 1)):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                self._create(actor=bad_actor)
        for label_kwargs in (
            {'party': 'token=' + SECRET_MARKER},
            {'statement': 'password=' + SECRET_MARKER},
        ):
            with self.assertRaises(ChainOfResponsibilitySecretError) as ctx:
                self._create(**label_kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'chain_of_responsibility_secret_error'))
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        for pii_kwargs in (
            {'party': 'contact synthetic@example.invalid'},
            {'party': 'call +61 400 123 456'},
            {'statement': 'phone 0400 123 456 responsibility'},
        ):
            with self.assertRaises(ChainOfResponsibilityValidationError) as ctx:
                self._create(**pii_kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'chain_of_responsibility_validation_error'))
        with self.assertRaises(ChainOfResponsibilityValidationError) as ctx:
            self._create(extra_field='synthetic')
        self.assertEqual(str(ctx.exception),
                         'Unsupported fields are not accepted')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        # Secret-like actor is redacted, not echoed.
        redacted = self._create(
            tenant='ten_redacted', party='Example Redacted Party',
            role='scheduler', statement='Example Redacted Statement',
            actor='token=' + SECRET_MARKER)
        self.assertEqual(
            (redacted['created_by'], redacted['updated_by']),
            (REDACTED, REDACTED))
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))
        # Labels with dates remain valid (phone-like check requires 10 digits).
        dated = self._create(
            tenant='ten_dated', party='Example Dated Party', role='receiver',
            statement='Example responsibility statement 2026-12-22')
        self.assertEqual(dated['status'], 'pending')

        # Per-tenant limit enforced with no partial record/event.
        limited = PilotChainOfResponsibilityRegistry(
            ':memory:', now=lambda: T0, max_records_per_tenant=1,
            id_generator=lambda prefix: next(self.ids))
        limited.create_record(
            'ten_limit', party_label='Example Limit Party',
            party_role='loader',
            responsibility_statement_label='Example Limit Statement',
            actor='synthetic@example.invalid')
        with self.assertRaises(ChainOfResponsibilityLimitError) as ctx:
            limited.create_record(
                'ten_limit', party_label='Example Limit Party Two',
                party_role='loader',
                responsibility_statement_label='Example Limit Statement',
                actor='synthetic@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'chain_of_responsibility_limit_reached'))
        self.assertEqual(str(ctx.exception),
                         'Party responsibility record limit reached for this '
                         'tenant')
        self.assertEqual(len(limited.list_records('ten_limit')), 1)
        self.assertEqual(len(limited.list_history('ten_limit')), 1)

    def test_lifecycle_pending_acknowledged_revoked_history_and_errors(self):
        record = self._create()
        record_id = record['party_record_id']
        # Pending cannot be revoked before acknowledgement.
        with self.assertRaises(ChainOfResponsibilityStateError) as ctx:
            self.store.revoke_record('ten_a', record_id,
                                     actor='moderator@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'chain_of_responsibility_state_error'))
        self.assertEqual(str(ctx.exception),
                         'Pending party responsibility record must be '
                         'acknowledged before revocation')
        self.assertEqual(self.store.get_record('ten_a', record_id), record)
        self.assertEqual(len(self.store.get_history('ten_a', record_id)), 1)

        acknowledged = self.store.acknowledge_record(
            'ten_a', record_id, actor='acknowledger@example.invalid',
            at=T0 + 100)
        self.assertEqual(
            (acknowledged['status'], acknowledged['is_pending'],
             acknowledged['is_acknowledged'], acknowledged['is_revoked'],
             acknowledged['revision'], acknowledged['acknowledged_by'],
             acknowledged['acknowledged_at'], acknowledged['updated_by'],
             acknowledged['updated_at'], acknowledged['revoked_by'],
             acknowledged['revoked_at'], acknowledged['revocation_reason']),
            ('acknowledged', False, True, False, 2,
             'acknowledger@example.invalid', _iso(T0 + 100),
             'acknowledger@example.invalid', _iso(T0 + 100), None, None,
             None))
        self.assert_no_secret_text(acknowledged)
        with self.assertRaises(ChainOfResponsibilityStateError) as ctx:
            self.store.acknowledge_party('ten_a', record_id)
        self.assertEqual(str(ctx.exception),
                         'Party responsibility record is already acknowledged')
        self.assertEqual(self.store.get_record('ten_a', record_id)['revision'], 2)
        self.assertEqual(self.store.get_record('ten_a', record_id)['acknowledged_at'],
                         _iso(T0 + 100))

        for bad_reason in ('token=' + SECRET_MARKER,
                           'contact synthetic@example.invalid',
                           'r' * (MAX_REASON_CHARS + 1),
                           'bad\x00reason'):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                self.store.revoke_record(
                    'ten_a', record_id, reason=bad_reason,
                    actor='moderator@example.invalid')
        with self.assertRaises(ChainOfResponsibilityValidationError):
            self.store.revoke_record(
                'ten_a', record_id, actor='moderator@example.invalid',
                extra_field='x')
        self.assertEqual(self.store.get_record('ten_a', record_id)['status'],
                         'acknowledged')
        self.assertEqual(len(self.store.get_history('ten_a', record_id)), 2)

        revoked = self.store.revoke_record(
            'ten_a', record_id, actor='moderator@example.invalid',
            reason='Synthetic acknowledgement withdrawn', at=T0 + 200)
        self.assertEqual(
            (revoked['status'], revoked['is_pending'],
             revoked['is_acknowledged'], revoked['is_revoked'],
             revoked['revision'], revoked['acknowledged_by'],
             revoked['acknowledged_at'], revoked['revoked_by'],
             revoked['revoked_at'], revoked['revocation_reason'],
             revoked['updated_by'], revoked['updated_at']),
            ('revoked', False, False, True, 3,
             'acknowledger@example.invalid', _iso(T0 + 100),
             'moderator@example.invalid', _iso(T0 + 200),
             'Synthetic acknowledgement withdrawn',
             'moderator@example.invalid', _iso(T0 + 200)))
        self.assert_no_secret_text(revoked)
        for op, message in (
            (lambda: self.store.acknowledge_record('ten_a', record_id),
             'Revoked party responsibility record cannot be acknowledged'),
            (lambda: self.store.revoke_record('ten_a', record_id),
             'Party responsibility record is already revoked'),
        ):
            with self.assertRaises(ChainOfResponsibilityStateError) as ctx:
                op()
            self.assertEqual(str(ctx.exception), message)
        history = self.store.get_history('ten_a', record_id)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'acknowledged', 'revoked'])
        self.assertEqual(history[1]['actor'], 'acknowledger@example.invalid')
        self.assertEqual(history[1]['detail'], {
            'previous_status': 'pending', 'status': 'acknowledged',
            'revision': 2})
        self.assertEqual(history[2]['detail'], {
            'previous_status': 'acknowledged', 'status': 'revoked',
            'reason': 'Synthetic acknowledgement withdrawn', 'revision': 3})

        # Actor secret redaction on lifecycle events.
        redacted = self._create(
            tenant='ten_actor', party='Example Actor Party', role='driver',
            statement='Example Actor Statement')
        ack = self.store.acknowledge_record(
            'ten_actor', redacted['party_record_id'],
            actor='token=' + SECRET_MARKER)
        self.assertEqual((ack['acknowledged_by'], ack['updated_by']),
                         (REDACTED, REDACTED))
        rev = self.store.revoke_record(
            'ten_actor', redacted['party_record_id'], actor=None)
        self.assertEqual(rev['revoked_by'], 'system')
        self.assertNotIn(SECRET_MARKER, json.dumps(
            self.store.list_history('ten_actor')))

        # Missing/foreign ids raise generic not-found with no mutation/events.
        for tenant, missing_id in (('ten_a', 'crp_' + '0' * 24),
                                   ('ten_b', record_id)):
            with self.assertRaises(ChainOfResponsibilityNotFoundError) as ctx:
                self.store.acknowledge_record(tenant, missing_id)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (404, 'chain_of_responsibility_not_found'))
            self.assertEqual(str(ctx.exception),
                             'Party responsibility record not found')
            with self.assertRaises(ChainOfResponsibilityNotFoundError):
                self.store.revoke_record(tenant, missing_id)
        self.assertEqual(self.store.get_record('ten_a', record_id)['revision'], 3)

    def assert_no_secret_text(self, value):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for secret in (SECRET_MARKER, 'token=' + SECRET_MARKER):
            self.assertNotIn(secret, text)
        for marker in ('Traceback', 'OperationalError'):
            self.assertNotIn(marker, text)

    def test_list_filters_order_pagination_history_aliases_and_clock_forms(self):
        alpha = self._create(party='Example Alpha', role='consignor',
                             statement='Example Statement One')
        beta = self._create(party='Example Beta', role='carrier',
                            statement='Example Statement Two')
        gamma = self._create(party='Example Gamma', role='consignor',
                             statement='Example Statement Three')
        self.store.acknowledge_record('ten_a', beta['party_record_id'],
                                      actor='synthetic@example.invalid')
        listed = self.store.list_records('ten_a')
        self.assertEqual(
            [row['party_record_id'] for row in listed],
            [alpha['party_record_id'], beta['party_record_id'],
             gamma['party_record_id']])
        self.assertEqual(set(listed[0]), PUBLIC_FIELDS)
        self.assertEqual(
            self.store.list_records('ten_a', status='acknowledged')[0]
            ['party_record_id'], beta['party_record_id'])
        self.assertEqual(self.store.list_records(
            'ten_a', status='pending')[0]['party_record_id'],
            alpha['party_record_id'])
        self.assertEqual(len(self.store.list_records(
            'ten_a', party_role='consignor')), 2)
        self.assertEqual(self.store.list_records(
            'ten_a', party_label='  EXAMPLE   ALPHA  ')[0]
            ['party_record_id'], alpha['party_record_id'])
        self.assertEqual(self.store.list_records(
            'ten_a', status='revoked'), [])
        paged = self.store.list_records('ten_a', limit=1, offset=1)
        self.assertEqual([row['party_record_id'] for row in paged],
                         [beta['party_record_id']])
        self.assertEqual(self.store.list_records('ten_b'), [])

        history = self.store.list_history('ten_a')
        self.assertEqual(
            [row['action'] for row in history],
            ['created', 'created', 'created', 'acknowledged'])
        self.assertEqual(self.store.list_events(
            'ten_a', beta['party_record_id'])[0]['action'], 'created')
        self.assertEqual(self.store.list_audit(
            'ten_a', action='acknowledged')[0]['party_record_id'],
            beta['party_record_id'])
        self.assertEqual(self.store.get_history(
            'ten_a', beta['party_record_id'], limit=1, offset=1)[0]['action'],
            'acknowledged')
        for op in (
            lambda: self.store.list_records('ten_a', status='bad'),
            lambda: self.store.list_records('ten_a', party_role='broker'),
            lambda: self.store.list_records('ten_a', limit=0),
            lambda: self.store.list_records('ten_a', limit=501),
            lambda: self.store.list_records('ten_a', offset=-1),
            lambda: self.store.list_history('ten_a', action='bad'),
            lambda: self.store.list_history('ten_a', 'bad-id'),
        ):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                op()

        # Clock formats: aware datetime, ISO string, epoch; invalid fail safe.
        for clock_value in (datetime.fromtimestamp(T0, UTC), _iso(T0), T0):
            store = PilotChainOfResponsibilityRegistry(
                ':memory:', now=lambda v=clock_value: v,
                id_generator=lambda prefix: next(self.ids))
            record = store.create_record(
                'ten_x', party_label='Example Clock Party',
                party_role='driver',
                responsibility_statement_label='Example Clock Statement',
                actor='synthetic@example.invalid')
            self.assertEqual(record['created_at'], _iso(T0))
        for bad_now in (lambda: datetime(2026, 1, 1), lambda: 'naive',
                        lambda: 1 / 0, lambda: float('nan')):
            store = PilotChainOfResponsibilityRegistry(
                ':memory:', now=bad_now)
            with self.assertRaises(ChainOfResponsibilityValidationError):
                store.create_record(
                    'ten_x', party_label='Example Bad Clock',
                    party_role='loader',
                    responsibility_statement_label='Example Statement',
                    actor='synthetic@example.invalid')
        bad_at = PilotChainOfResponsibilityRegistry(
            ':memory:', now=lambda: T0)
        record = bad_at.create_record(
            'ten_x', party_label='Example Bad At', party_role='receiver',
            responsibility_statement_label='Example Statement',
            actor='synthetic@example.invalid')
        for bad in ('not-a-date', '2026-01-01T00:00:00', True, math.inf):
            with self.assertRaises(ChainOfResponsibilityValidationError):
                bad_at.acknowledge_record(
                    'ten_x', record['party_record_id'], at=bad)
        self.assertIsNone(bad_at.get_record('ten_x', 'crp_' + '0' * 24))

    def test_tenant_isolation_same_labels_and_ids(self):
        record_a = self._create(
            tenant='ten_a', party='Example Shared Party', role='scheduler',
            statement='Example Shared Statement')
        record_b = self.store.create_record(
            'ten_b', party_label='Example Shared Party',
            party_role='scheduler',
            responsibility_statement_label='Example Shared Statement',
            actor='synthetic-b@example.invalid')
        id_a = record_a['party_record_id']
        id_b = record_b['party_record_id']
        self.assertNotEqual(id_a, id_b)
        self.assertEqual(self.store.get_record('ten_b', id_b)['tenant_id'],
                         'ten_b')
        self.assertIsNone(self.store.get_record('ten_b', id_a))
        self.assertEqual(self.store.list_records('ten_b'), [record_b])
        self.assertEqual(self.store.list_records(
            'ten_b', party_label='example shared party'), [record_b])
        self.assertEqual(self.store.list_history('ten_b')[0]['tenant_id'],
                         'ten_b')
        self.assertEqual(self.store.list_history('ten_b', id_a), [])
        self.assertEqual(self.store.get_history('ten_b', id_a), [])
        with self.assertRaises(ChainOfResponsibilityNotFoundError):
            self.store.acknowledge_record('ten_b', id_a)
        with self.assertRaises(ChainOfResponsibilityNotFoundError):
            self.store.revoke_record('ten_b', id_a)
        self.assertEqual(self.store.get_record('ten_a', id_a)['status'],
                         'pending')
        self.assertEqual(self.store.get_record('ten_a', id_a)['revision'], 1)

        # Same explicit generated id may exist independently in two tenants.
        fixed_ids = iter(['crp_' + 'a' * 24])
        fixed = PilotChainOfResponsibilityRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: next(fixed_ids))
        first_a = fixed.create_record(
            'ten_a', party_label='Example Same Id', party_role='consignor',
            responsibility_statement_label='Example Statement',
            actor='synthetic@example.invalid')
        fixed_ids = iter(['crp_' + 'a' * 24])
        # A second store cannot share identity; in-memory independent stores
        # prove same id string is valid in another tenant when generated.
        fixed_b = PilotChainOfResponsibilityRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: next(fixed_ids))
        first_b = fixed_b.create_record(
            'ten_b', party_label='Example Same Id', party_role='consignor',
            responsibility_statement_label='Example Statement',
            actor='synthetic@example.invalid')
        self.assertEqual(first_a['party_record_id'],
                         first_b['party_record_id'])

    def test_persistence_reopen_triggers_schema_id_collision_and_hygiene(self):
        raw_path = self.root / 'durable' / 'chain.sqlite3'
        store = PilotChainOfResponsibilityRegistry(
            raw_path, now=lambda: T0,
            id_generator=lambda prefix: next(self.ids))
        created = store.create_record(
            'ten_a', party_label='Example Durable Party',
            party_role='consignor',
            responsibility_statement_label='Example Durable Statement',
            actor='synthetic@example.invalid')
        record_id = created['party_record_id']
        store.acknowledge_record('ten_a', record_id,
                                 actor='synthetic@example.invalid', at=T0 + 10)
        store.revoke_record('ten_a', record_id, actor='synthetic@example.invalid',
                            reason='Synthetic durable revoke', at=T0 + 20)
        second = store.create_record(
            'ten_b', party_label='Example Durable Pending',
            party_role='receiver',
            responsibility_statement_label='Example Durable Statement',
            actor='synthetic@example.invalid')
        store.close()
        self.assertEqual(stat.S_IMODE(raw_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(raw_path.parent.stat().st_mode), 0o700)
        with sqlite3.connect(raw_path) as db:
            columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({PARTY_RECORDS_TABLE})')}
            event_columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({PARTY_EVENTS_TABLE})')}
            raw_bytes = raw_path.read_bytes()
        self.assertTrue({
            'party_label', 'party_key', 'party_role',
            'responsibility_statement_label', 'status', 'revision',
            'acknowledged_by', 'acknowledged_at', 'revoked_by', 'revoked_at',
            'revocation_reason'} <= columns)
        self.assertIn('detail', event_columns)
        lowered = {column.lower() for column in columns | event_columns}
        for fragment in ('email', 'phone', 'address', 'password', 'token',
                         'secret', 'customer', 'price', 'cost', 'currency',
                         'license', 'passport', 'birth'):
            self.assertFalse(any(fragment in column for column in lowered),
                             fragment)
        self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)

        with sqlite3.connect(raw_path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {PARTY_RECORDS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {PARTY_RECORDS_TABLE} SET party_label=?'
                    ' WHERE party_record_id=?', ('Tampered', record_id))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {PARTY_RECORDS_TABLE} SET status=?,'
                    ' revision=revision+1, updated_by=?, updated_at=?,'
                    ' revoked_by=?, revoked_at=?'
                    ' WHERE party_record_id=?',
                    ('revoked', 'x', _iso(T0), 'x', _iso(T0),
                     second['party_record_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {PARTY_RECORDS_TABLE} SET acknowledged_by=?,'
                    ' acknowledged_at=? WHERE party_record_id=?',
                    ('Tampered', _iso(T0), record_id))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {PARTY_RECORDS_TABLE} SET status=?,'
                    ' revision=revision+1, updated_by=?, updated_at=?'
                    ' WHERE party_record_id=?',
                    ('pending', 'x', _iso(T0), record_id))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {PARTY_RECORDS_TABLE} SET status=?,'
                    ' revision=revision+1, updated_by=?, updated_at=?,'
                    ' acknowledged_by=?, acknowledged_at=?'
                    ' WHERE party_record_id=?',
                    ('acknowledged', 'x', _iso(T0), None, None,
                     second['party_record_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {PARTY_EVENTS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {PARTY_EVENTS_TABLE} SET actor=?', ('x',))

        reopened = PilotChainOfResponsibilityRegistry(
            raw_path, now=lambda: T0)
        try:
            got = reopened.get_record('ten_a', record_id)
            self.assertEqual(
                (got['status'], got['revision'], got['acknowledged_by'],
                 got['revoked_by'], got['revocation_reason']),
                ('revoked', 3, 'synthetic@example.invalid',
                 'synthetic@example.invalid', 'Synthetic durable revoke'))
            self.assertEqual(
                [row['action'] for row in reopened.list_history('ten_a')],
                ['created', 'acknowledged', 'revoked'])
            pending = reopened.get_record('ten_b', second['party_record_id'])
            self.assertEqual((pending['status'], pending['revision']),
                             ('pending', 1))

            # Collision retry in same tenant: repeated id retried then fresh.
            collision_ids = iter(['crp_' + 'a' * 24, 'crp_' + 'a' * 24,
                                  'crp_' + 'b' * 24])
            colliding = PilotChainOfResponsibilityRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda prefix: next(collision_ids))
            first = colliding.create_record(
                'ten_c', party_label='Example Collision One',
                party_role='loader',
                responsibility_statement_label='Example Statement',
                actor='synthetic@example.invalid')
            second_c = colliding.create_record(
                'ten_c', party_label='Example Collision Two',
                party_role='loader',
                responsibility_statement_label='Example Statement',
                actor='synthetic@example.invalid')
            self.assertEqual(first['party_record_id'], 'crp_' + 'a' * 24)
            self.assertEqual(second_c['party_record_id'], 'crp_' + 'b' * 24)
            # Generator exhausted with repeated same id raises storage error.
            exhausted_ids = iter(['crp_' + 'c' * 24] * 20)
            exhausted = PilotChainOfResponsibilityRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda prefix: next(exhausted_ids))
            exhausted.create_record(
                'ten_e', party_label='Example Exhausted One',
                party_role='scheduler',
                responsibility_statement_label='Example Statement',
                actor='synthetic@example.invalid')
            with self.assertRaises(ChainOfResponsibilityStorageError):
                exhausted.create_record(
                    'ten_e', party_label='Example Exhausted Two',
                    party_role='scheduler',
                    responsibility_statement_label='Example Statement',
                    actor='synthetic@example.invalid')
            with self.assertRaises(ChainOfResponsibilityValidationError):
                PilotChainOfResponsibilityRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=lambda prefix: 'bad-id').create_record(
                        'ten_e', party_label='Example Bad Gen',
                        party_role='driver',
                        responsibility_statement_label='Example Statement',
                        actor='synthetic@example.invalid')
            bad_clock = PilotChainOfResponsibilityRegistry(
                ':memory:', id_generator=lambda prefix: 'crp_' + 'd' * 24)
            bad_clock._now = lambda: 1 / 0
            with self.assertRaises(ChainOfResponsibilityValidationError):
                bad_clock.create_record(
                    'ten_e', party_label='Example Bad Clock',
                    party_role='driver',
                    responsibility_statement_label='Example Statement',
                    actor='synthetic@example.invalid')
        finally:
            reopened.close()

        # Pure-stdlib/SQLite imports only; no network/email/legal-advice hooks.
        source = Path(chain_mod.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split('.')[0]
                               for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split('.')[0])
        self.assertTrue(imports <= {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth'}, imports)
        for forbidden in ('socket', 'urllib', 'http', 'smtplib', 'requests',
                          'email', 'subprocess'):
            self.assertNotIn(forbidden, imports)
        self.assertIn('not legal advice', source.lower())
        self.assertNotIn('legal advice provided', source.lower())


if __name__ == '__main__':
    unittest.main()
