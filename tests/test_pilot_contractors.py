"""Synthetic tests for tenant pilot contractor registry (A393).

Temp private SQLite files / in-memory databases, injected deterministic clocks
and synthetic labels only. No real company identity, licences, insurance,
permits, personal data, secrets, network, email, provider or external calls.
Proves:
- constants/constructor/private perms 0600/0700/context/closed/invalid paths/
  aliases/max bounds/id collision retry/exhaustion/bad generator/clock forms;
- create validation, exact public fields, invited lifecycle, engagement
  window boundaries/validation, all labels secret/PII-free, compliance label
  caller-supplied honesty flags/notice, actor redaction, unsupported extra
  fields, per-tenant limit and append-only created event;
- lifecycle invited->active->suspended->active->closed, metadata/revision/
  reason/history, idempotent same-status no-op, illegal transitions, closed
  terminal, missing/foreign atomic errors;
- list filters/order/pagination and history aliases/action validation;
- strict tenant isolation across records/status/list/history and independent
  same labels/ids per tenant;
- persistence/reopen/private permissions/schema privacy/no-secret raw bytes/
  SQLite retention, immutability, transition, closed-terminal and event
  triggers, id collision retry/exhaustion and pure-stdlib import hygiene.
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

from corridor_lifeline import pilot_contractors as contractors_mod
from corridor_lifeline.pilot_contractors import (
    CONTRACTOR_EVENTS_TABLE,
    CONTRACTOR_ID_PATTERN,
    CONTRACTOR_ID_PREFIX,
    CONTRACTOR_STATUSES,
    CONTRACTORS_TABLE,
    ContractorLimitError,
    ContractorNotFoundError,
    ContractorRegistry,
    ContractorRegistryError,
    ContractorSecretError,
    ContractorStateError,
    ContractorStorageError,
    ContractorStore,
    ContractorTransitionError,
    ContractorValidationError,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_CONTRACTORS_PER_TENANT,
    EVENT_ACTIONS,
    HARD_MAX_CONTRACTORS_PER_TENANT,
    ID_ALLOCATION_ATTEMPTS,
    LABEL_ONLY_NOTICE,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_ID_LENGTH,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_REASON_CHARS,
    MAX_TENANT_ID_LENGTH,
    PilotContractorRegistry,
    PilotContractorStore,
    REDACTED,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
SECRET_MARKER = 'SYNTHETIC_A393_SECRET_MARKER_DO_NOT_ECHO'
PUBLIC_FIELDS = {
    'tenant_id', 'contractor_id', 'company_label', 'trade_label',
    'site_label', 'compliance_label', 'engagement_start', 'engagement_end',
    'status', 'is_invited', 'is_active', 'is_suspended', 'is_closed',
    'revision', 'created_by', 'created_at', 'updated_by', 'updated_at',
    'status_changed_by', 'status_changed_at', 'labels_only',
    'compliance_verified', 'identity_verified', 'licence_verified',
    'label_only_notice', 'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'contractor_id', 'action', 'actor', 'at',
    'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


class PilotContractorRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = [T0]
        self.ids = iter('ctr_%024x' % index for index in range(1, 80))
        self.store = PilotContractorRegistry(
            self.root / 'pilot.sqlite3', now=lambda: self.clock[0],
            id_generator=lambda prefix: next(self.ids))

    def _create(self, tenant='ten_a', *, company='Example Contractor One',
                trade='Example Trade Haulage', site='Example Site One',
                compliance='Example compliance label only',
                start=T0 - 3600, end=T0 + 86400,
                actor='admin@example.invalid', at=None, **extra):
        return self.store.create_contractor(
            tenant, company_label=company, trade_label=trade,
            site_label=site, compliance_label=compliance,
            engagement_start=start, engagement_end=end, actor=actor, at=at,
            **extra)

    def test_constants_constructor_storage_aliases_context_and_closed(self):
        self.assertEqual(CONTRACTOR_ID_PREFIX, 'ctr_')
        self.assertEqual(CONTRACTOR_ID_PATTERN, r'^ctr_[0-9a-f]{24}$')
        self.assertEqual(CONTRACTOR_STATUSES, (
            'invited', 'active', 'suspended', 'closed'))
        self.assertEqual(LEGAL_TRANSITIONS, {
            'invited': ('active',),
            'active': ('suspended', 'closed'),
            'suspended': ('active', 'closed'),
            'closed': (),
        })
        self.assertEqual(EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(DEFAULT_MAX_CONTRACTORS_PER_TENANT, 500)
        self.assertEqual(HARD_MAX_CONTRACTORS_PER_TENANT, 1000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertIn('caller-supplied and unverified', LABEL_ONLY_NOTICE)
        self.assertIn('not evidence of real company identity', LABEL_ONLY_NOTICE)
        self.assertIs(PilotContractorStore, PilotContractorRegistry)
        self.assertIs(ContractorRegistry, PilotContractorRegistry)
        self.assertIs(ContractorStore, PilotContractorRegistry)

        db_path = self.root / 'nested' / 'contractors.sqlite3'
        store = PilotContractorRegistry(
            db_path, now=lambda: T0, max_contractors_per_tenant=3)
        try:
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(db_path.parent.stat().st_mode), 0o700)
            record = store.create_contractor(
                'ten_a', company_label='Example Company',
                trade_label='Example Trade', site_label='Example Site',
                compliance_label='Example Compliance Label',
                engagement_start=_dt(T0), engagement_end=_dt(T0 + 3600),
                actor='synthetic@example.invalid')
            self.assertRegex(record['contractor_id'], CONTRACTOR_ID_PATTERN)
            with sqlite3.connect(db_path) as db:
                names = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                triggers = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({CONTRACTORS_TABLE, CONTRACTOR_EVENTS_TABLE} <= names)
            self.assertTrue({
                'trg_pilot_contractors_no_delete',
                'trg_pilot_contractors_immutable',
                'trg_pilot_contractors_closed_terminal',
                'trg_pilot_contractors_status_transition',
                'trg_pilot_contractors_status_metadata',
                'trg_pilot_contractor_events_no_update',
                'trg_pilot_contractor_events_no_delete',
            } <= triggers)
        finally:
            store.close()
            store.close()
        with self.assertRaises(ContractorStorageError) as ctx:
            store.list_contractors('ten_a')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (503, 'contractor_storage_unavailable'))
        self.assertEqual(str(ctx.exception), 'Contractor registry storage is closed')

        with PilotContractorRegistry(':memory:', now=lambda: T0) as memory:
            memory.create_contractor(
                'ten_a', company_label='Example Company',
                trade_label='Example Trade', site_label='Example Site',
                compliance_label='Example Compliance Label',
                engagement_start=_dt(T0), engagement_end=_dt(T0 + 3600),
                actor='synthetic@example.invalid')
        with self.assertRaises(ContractorStorageError):
            memory.list_contractors('ten_a')

        for bad_max in (0, -1, True, 1001, '5', None):
            with self.assertRaises(ContractorValidationError):
                PilotContractorRegistry(
                    ':memory:', max_contractors_per_tenant=bad_max)
        for bad_now in (1, 'now', True):
            with self.assertRaises(ContractorValidationError):
                PilotContractorRegistry(':memory:', now=bad_now)
        for bad_gen in (1, 'gen', True):
            with self.assertRaises(ContractorValidationError):
                PilotContractorRegistry(':memory:', id_generator=bad_gen)
        for bad_path in ('', '   ', self.root):
            with self.assertRaises((ContractorStorageError,
                                    ContractorValidationError)):
                PilotContractorRegistry(bad_path)
        link = self.root / 'link.sqlite3'
        try:
            link.symlink_to(self.root / 'pilot.sqlite3')
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(ContractorStorageError):
                PilotContractorRegistry(link)

    def test_create_validation_exact_fields_honesty_secret_pii_and_limit(self):
        created = self._create(at=T0)
        self.assertEqual(set(created), PUBLIC_FIELDS)
        contractor_id = created['contractor_id']
        self.assertRegex(contractor_id, re.compile(CONTRACTOR_ID_PATTERN))
        self.assertEqual(created, {
            'tenant_id': 'ten_a',
            'contractor_id': contractor_id,
            'company_label': 'Example Contractor One',
            'trade_label': 'Example Trade Haulage',
            'site_label': 'Example Site One',
            'compliance_label': 'Example compliance label only',
            'engagement_start': _iso(T0 - 3600),
            'engagement_end': _iso(T0 + 86400),
            'status': 'invited',
            'is_invited': True,
            'is_active': False,
            'is_suspended': False,
            'is_closed': False,
            'revision': 1,
            'created_by': 'admin@example.invalid',
            'created_at': _iso(T0),
            'updated_by': 'admin@example.invalid',
            'updated_at': _iso(T0),
            'status_changed_by': None,
            'status_changed_at': None,
            'labels_only': True,
            'compliance_verified': False,
            'identity_verified': False,
            'licence_verified': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        })
        history = self.store.list_history('ten_a')
        self.assertEqual(history, [{
            'event_id': 1,
            'tenant_id': 'ten_a',
            'contractor_id': contractor_id,
            'action': 'created',
            'actor': 'admin@example.invalid',
            'at': _iso(T0),
            'detail': {
                'company_label': 'Example Contractor One',
                'trade_label': 'Example Trade Haulage',
                'site_label': 'Example Site One',
                'compliance_label': 'Example compliance label only',
                'engagement_start': _iso(T0 - 3600),
                'engagement_end': _iso(T0 + 86400),
                'status': 'invited',
                'revision': 1,
            },
        }])
        self.assertEqual(set(history[0]), EVENT_FIELDS)

        # Engagement window validation: equal/reversed/invalid aware formats.
        for start, end in ((T0, T0), (T0 + 10, T0),
                           ('2026-01-01T00:00:00', _iso(T0)),
                           (_iso(T0), 'not-a-time'),
                           (True, _iso(T0)),
                           (float('inf'), _iso(T0))):
            with self.assertRaises(ContractorValidationError):
                self._create(start=start, end=end)
        # Equal instant accepted only when end > start strictly; ISO/epoch mix.
        mixed = self._create(
            tenant='ten_window', company='Example Window Company',
            trade='Example Window Trade', site='Example Window Site',
            compliance='Example Window Compliance',
            start=_iso(T0), end=T0 + 1)
        self.assertEqual(mixed['engagement_start'], _iso(T0))
        self.assertEqual(mixed['engagement_end'], _iso(T0 + 1))

        # Label validation and secret/PII rejection with non-echo errors.
        for bad_company in ('', '   ', 'bad\x00company',
                            'x' * (MAX_LABEL_CHARS + 1)):
            with self.assertRaises(ContractorValidationError):
                self._create(company=bad_company)
        for bad_trade in ('', 'bad\ntrade', 'y' * (MAX_LABEL_CHARS + 1)):
            with self.assertRaises(ContractorValidationError):
                self._create(trade=bad_trade)
        for bad_site in ('', 'bad\x7fsite'):
            with self.assertRaises(ContractorValidationError):
                self._create(site=bad_site)
        for bad_compliance in ('', 'z' * (MAX_LABEL_CHARS + 1)):
            with self.assertRaises(ContractorValidationError):
                self._create(compliance=bad_compliance)
        for kwargs in (
            {'company': 'token=' + SECRET_MARKER},
            {'trade': 'password=' + SECRET_MARKER},
            {'site': 'secret=' + SECRET_MARKER},
            {'compliance': 'api_key=' + SECRET_MARKER},
        ):
            with self.assertRaises(ContractorSecretError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'contractor_secret_error'))
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        for kwargs in (
            {'company': 'contact synthetic@example.invalid'},
            {'trade': 'call +61 400 123 456'},
            {'site': 'phone 0400 123 456 site'},
            {'compliance': 'email contractor@example.invalid'},
        ):
            with self.assertRaises(ContractorValidationError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'contractor_validation_error'))
        for bad_tenant in ('', ' ten', 'ten ', 'te n',
                           't' * (MAX_TENANT_ID_LENGTH + 1)):
            with self.assertRaises(ContractorValidationError):
                self._create(tenant=bad_tenant)
        for bad_actor in ('', 'bad\x00actor', 'a' * (MAX_ACTOR_CHARS + 1)):
            with self.assertRaises(ContractorValidationError):
                self._create(actor=bad_actor)
        with self.assertRaises(ContractorValidationError) as ctx:
            self._create(extra_field='synthetic')
        self.assertEqual(str(ctx.exception), 'Unsupported fields are not accepted')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        # Actor secret-like stored redacted; secret never appears in record.
        redacted = self._create(
            tenant='ten_redacted', company='Example Redacted Company',
            actor='token=' + SECRET_MARKER)
        self.assertEqual((redacted['created_by'], redacted['updated_by']),
                         (REDACTED, REDACTED))
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))
        # Date-like compliance labels remain valid (phone-like needs >=10 digits).
        dated = self._create(
            tenant='ten_dated', company='Example Dated Company',
            compliance='Example compliance label 2026-12-22')
        self.assertEqual(dated['status'], 'invited')

        # Per-tenant cap enforced with no partial row/event.
        limited = PilotContractorRegistry(
            ':memory:', now=lambda: T0, max_contractors_per_tenant=1,
            id_generator=lambda prefix: next(self.ids))
        limited.create_contractor(
            'ten_limit', company_label='Example Limit Company',
            trade_label='Example Limit Trade', site_label='Example Limit Site',
            compliance_label='Example Limit Compliance',
            engagement_start=_dt(T0), engagement_end=_dt(T0 + 3600),
            actor='synthetic@example.invalid')
        with self.assertRaises(ContractorLimitError) as ctx:
            limited.create_contractor(
                'ten_limit', company_label='Example Limit Company Two',
                trade_label='Example Limit Trade', site_label='Example Limit Site',
                compliance_label='Example Limit Compliance',
                engagement_start=_dt(T0), engagement_end=_dt(T0 + 3600),
                actor='synthetic@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'contractor_limit_reached'))
        self.assertEqual(str(ctx.exception),
                         'Contractor limit reached for this tenant')
        self.assertEqual(len(limited.list_contractors('ten_limit')), 1)
        self.assertEqual(len(limited.list_history('ten_limit')), 1)

    def test_lifecycle_transitions_metadata_history_and_atomic_errors(self):
        record = self._create()
        cid = record['contractor_id']
        # invited cannot jump to suspended or closed; same invited is no-op.
        for target in ('suspended', 'closed'):
            with self.assertRaises(ContractorTransitionError) as ctx:
                self.store.set_status('ten_a', cid, target)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (409, 'contractor_transition_error'))
            self.assertEqual(str(ctx.exception),
                             'Contractor status transition is not allowed')
        same_invited = self.store.set_status('ten_a', cid, 'invited')
        self.assertEqual(same_invited, record)
        self.assertEqual(len(self.store.get_history('ten_a', cid)), 1)

        active = self.store.activate_contractor(
            'ten_a', cid, actor='coordinator@example.invalid',
            reason='Synthetic engagement approved', at=T0 + 10)
        self.assertEqual(
            (active['status'], active['is_invited'], active['is_active'],
             active['is_suspended'], active['is_closed'], active['revision'],
             active['status_changed_by'], active['status_changed_at'],
             active['updated_by'], active['updated_at']),
            ('active', False, True, False, False, 2,
             'coordinator@example.invalid', _iso(T0 + 10),
             'coordinator@example.invalid', _iso(T0 + 10)))
        active_same = self.store.activate_contractor(
            'ten_a', cid, actor='other@example.invalid', at=T0 + 20)
        self.assertEqual((active_same['revision'], active_same['updated_by']),
                         (2, 'coordinator@example.invalid'))
        # active cannot return to invited; can suspend.
        with self.assertRaises(ContractorTransitionError):
            self.store.set_status('ten_a', cid, 'invited')
        suspended = self.store.suspend_contractor(
            'ten_a', cid, actor='reviewer@example.invalid',
            reason='Synthetic review suspension', at=T0 + 30)
        self.assertEqual(
            (suspended['status'], suspended['is_active'],
             suspended['is_suspended'], suspended['revision']),
            ('suspended', False, True, 3))
        # suspended cannot go to invited; can reactivate.
        with self.assertRaises(ContractorTransitionError):
            self.store.set_status('ten_a', cid, 'invited')
        reactivated = self.store.activate_contractor(
            'ten_a', cid, actor='coordinator@example.invalid', at=T0 + 40)
        self.assertEqual((reactivated['status'], reactivated['revision']),
                         ('active', 4))
        closed = self.store.close_contractor(
            'ten_a', cid, actor='coordinator@example.invalid',
            reason='Synthetic engagement completed', at=T0 + 50)
        self.assertEqual(
            (closed['status'], closed['is_closed'], closed['is_active'],
             closed['revision'], closed['updated_by'], closed['updated_at']),
            ('closed', True, False, 5, 'coordinator@example.invalid',
             _iso(T0 + 50)))
        self.assertEqual(self.store.close_contractor('ten_a', cid), closed)
        for target in ('active', 'suspended', 'invited'):
            with self.assertRaises(ContractorStateError) as ctx:
                self.store.set_status('ten_a', cid, target)
            self.assertEqual(str(ctx.exception),
                             'Closed contractor cannot change status')
            self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(self.store.get_contractor('ten_a', cid), closed)
        self.assertEqual(len(self.store.get_history('ten_a', cid)), 5)
        history = self.store.get_history('ten_a', cid)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed', 'status_changed',
                          'status_changed', 'status_changed'])
        self.assertEqual(history[1]['detail'], {
            'previous_status': 'invited', 'status': 'active',
            'reason': 'Synthetic engagement approved', 'revision': 2})
        self.assertEqual(history[-1]['detail'], {
            'previous_status': 'active', 'status': 'closed',
            'reason': 'Synthetic engagement completed', 'revision': 5})

        # suspended -> closed also legal and closed is terminal.
        second = self._create(
            tenant='ten_a', company='Example Suspended Close Company',
            trade='Example Trade', site='Example Site')
        self.store.activate_contractor('ten_a', second['contractor_id'])
        self.store.suspend_contractor('ten_a', second['contractor_id'])
        closed_second = self.store.close_contractor(
            'ten_a', second['contractor_id'])
        self.assertEqual((closed_second['status'], closed_second['revision']),
                         ('closed', 4))

        # Invalid status/actor/reason/extra/missing/foreign atomic failures.
        for bad_status in ('bad', 'pending', '', None):
            with self.assertRaises(ContractorValidationError):
                self.store.set_status('ten_a', cid, bad_status)
        for bad_actor in ('', 'bad\x00actor', 'x' * (MAX_ACTOR_CHARS + 1)):
            with self.assertRaises(ContractorValidationError):
                self.store.set_status('ten_a', cid, 'active', actor=bad_actor)
        for bad_reason in ('token=' + SECRET_MARKER,
                           'contact synthetic@example.invalid',
                           'call 0400 123 456 reason',
                           'r' * (MAX_REASON_CHARS + 1),
                           'bad\x00reason'):
            with self.assertRaises(ContractorValidationError):
                self.store.set_status('ten_a', second['contractor_id'],
                                      'active', reason=bad_reason)
        with self.assertRaises(ContractorValidationError):
            self.store.set_status('ten_a', cid, 'active', extra_field='x')
        with self.assertRaises(ContractorNotFoundError) as ctx:
            self.store.set_status('ten_b', cid, 'active')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (404, 'contractor_not_found'))
        self.assertEqual(str(ctx.exception), 'Contractor not found')
        with self.assertRaises(ContractorNotFoundError):
            self.store.activate_contractor('ten_a', 'ctr_' + '0' * 24)
        # Missing id and invalid reason do not mutate/create events.
        third = self._create(
            tenant='ten_a', company='Example Failure Company',
            trade='Example Trade', site='Example Site')
        with self.assertRaises(ContractorValidationError):
            self.store.set_status('ten_a', third['contractor_id'], 'active',
                                  reason='token=' + SECRET_MARKER)
        self.assertEqual(
            (self.store.get_contractor('ten_a', third['contractor_id'])
             ['status'], self.store.get_contractor(
                 'ten_a', third['contractor_id'])['revision']),
            ('invited', 1))
        self.assertEqual(
            len(self.store.get_history('ten_a', third['contractor_id'])), 1)
        # Secret-like actor is redacted in status change metadata/event.
        redacted = self.store.activate_contractor(
            'ten_a', third['contractor_id'], actor='token=' + SECRET_MARKER)
        self.assertEqual((redacted['status_changed_by'], redacted['updated_by']),
                         (REDACTED, REDACTED))
        self.assertNotIn(SECRET_MARKER, json.dumps(
            self.store.get_history('ten_a', third['contractor_id'])))

    def test_list_filters_order_pagination_history_and_clock_forms(self):
        alpha = self._create(company='Example Alpha', trade='Example Trade A',
                             site='Example Site One')
        beta = self._create(company='Example Beta', trade='Example Trade B',
                            site='Example Site One')
        gamma = self._create(company='Example Gamma', trade='Example Trade A',
                             site='Example Site Two')
        self.store.activate_contractor('ten_a', beta['contractor_id'],
                                       actor='synthetic@example.invalid')
        self.store.activate_contractor('ten_a', gamma['contractor_id'],
                                       actor='synthetic@example.invalid')
        self.store.close_contractor('ten_a', gamma['contractor_id'],
                                    actor='synthetic@example.invalid')
        listed = self.store.list_contractors('ten_a')
        self.assertEqual(
            [row['contractor_id'] for row in listed],
            [alpha['contractor_id'], beta['contractor_id'],
             gamma['contractor_id']])
        self.assertEqual(set(listed[0]), PUBLIC_FIELDS)
        self.assertEqual(
            self.store.list_contractors('ten_a', status='active')[0]
            ['contractor_id'], beta['contractor_id'])
        self.assertEqual(
            self.store.list_contractors('ten_a', status='invited')[0]
            ['contractor_id'], alpha['contractor_id'])
        self.assertEqual(
            self.store.list_contractors('ten_a', status='closed')[0]
            ['contractor_id'], gamma['contractor_id'])
        self.assertEqual(
            self.store.list_contractors('ten_a', company_label=' example alpha')
            [0]['contractor_id'], alpha['contractor_id'])
        self.assertEqual(
            len(self.store.list_contractors('ten_a', trade_label='example trade a')), 2)
        self.assertEqual(
            self.store.list_contractors('ten_a', site_label='example site one')[0]
            ['contractor_id'], alpha['contractor_id'])
        paged = self.store.list_contractors('ten_a', limit=1, offset=1)
        self.assertEqual([row['contractor_id'] for row in paged],
                         [beta['contractor_id']])
        self.assertEqual(self.store.list_contractors('ten_b'), [])

        history = self.store.list_history('ten_a')
        self.assertEqual([row['action'] for row in history],
                         ['created', 'created', 'created', 'status_changed',
                          'status_changed', 'status_changed'])
        self.assertEqual(
            self.store.list_events('ten_a', beta['contractor_id'])[0]['action'],
            'created')
        self.assertEqual(
            self.store.list_audit('ten_a', action='status_changed')[0]
            ['contractor_id'], beta['contractor_id'])
        self.assertEqual(
            self.store.get_history('ten_a', beta['contractor_id'],
                                   limit=1, offset=1)[0]['action'],
            'status_changed')
        for op in (
            lambda: self.store.list_contractors('ten_a', status='bad'),
            lambda: self.store.list_contractors('ten_a', limit=0),
            lambda: self.store.list_contractors('ten_a', limit=501),
            lambda: self.store.list_contractors('ten_a', offset=-1),
            lambda: self.store.list_history('ten_a', action='bad'),
            lambda: self.store.list_history('ten_a', 'bad-id'),
        ):
            with self.assertRaises(ContractorValidationError):
                op()

        # Clock formats for created/updated timestamps; invalid clock/at fail.
        for clock_value in (_dt(T0), _iso(T0), T0):
            store = PilotContractorRegistry(
                ':memory:', now=lambda v=clock_value: v,
                id_generator=lambda prefix: next(self.ids))
            record = store.create_contractor(
                'ten_clock', company_label='Example Clock Company',
                trade_label='Example Clock Trade', site_label='Example Clock Site',
                compliance_label='Example Clock Compliance',
                engagement_start=_dt(T0), engagement_end=_dt(T0 + 60),
                actor='synthetic@example.invalid')
            self.assertEqual(record['created_at'], _iso(T0))
        for bad_now in (lambda: datetime(2026, 1, 1), lambda: 'naive',
                        lambda: 1 / 0, lambda: float('nan')):
            store = PilotContractorRegistry(':memory:', now=bad_now)
            with self.assertRaises(ContractorValidationError):
                store.create_contractor(
                    'ten_badclock', company_label='Example Bad Clock',
                    trade_label='Example Trade', site_label='Example Site',
                    compliance_label='Example Compliance',
                    engagement_start=_dt(T0), engagement_end=_dt(T0 + 60),
                    actor='synthetic@example.invalid')
        bad_at_store = PilotContractorRegistry(':memory:', now=lambda: T0)
        rec = bad_at_store.create_contractor(
            'ten_badat', company_label='Example Bad At',
            trade_label='Example Trade', site_label='Example Site',
            compliance_label='Example Compliance',
            engagement_start=_dt(T0), engagement_end=_dt(T0 + 60),
            actor='synthetic@example.invalid')
        for bad in ('not-a-date', '2026-01-01T00:00:00', True, math.inf):
            with self.assertRaises(ContractorValidationError):
                bad_at_store.activate_contractor(
                    'ten_badat', rec['contractor_id'], at=bad)
        self.assertIsNone(bad_at_store.get_contractor(
            'ten_badat', 'ctr_' + '0' * 24))

    def test_tenant_isolation_same_labels_and_ids(self):
        first = self._create(
            tenant='ten_a', company='Example Shared Company',
            trade='Example Shared Trade', site='Example Shared Site',
            compliance='Example Shared Compliance')
        second = self._create(
            tenant='ten_b', company='Example Shared Company',
            trade='Example Shared Trade', site='Example Shared Site',
            compliance='Example Shared Compliance')
        id_a = first['contractor_id']
        id_b = second['contractor_id']
        self.assertNotEqual(id_a, id_b)
        self.assertEqual(self.store.get_contractor('ten_b', id_b)['tenant_id'],
                         'ten_b')
        self.assertIsNone(self.store.get_contractor('ten_b', id_a))
        self.assertEqual(self.store.list_contractors('ten_b'), [second])
        self.assertEqual(
            self.store.list_contractors('ten_b',
                                        company_label='example shared company'),
            [second])
        self.assertEqual(self.store.list_history('ten_b')[0]['tenant_id'], 'ten_b')
        self.assertEqual(self.store.list_history('ten_b', id_a), [])
        self.assertEqual(self.store.get_history('ten_b', id_a), [])
        with self.assertRaises(ContractorNotFoundError):
            self.store.activate_contractor('ten_b', id_a)
        with self.assertRaises(ContractorNotFoundError):
            self.store.set_status('ten_a', id_b, 'active')
        self.assertEqual(self.store.get_contractor('ten_a', id_a)['status'],
                         'invited')
        self.assertEqual(self.store.get_contractor('ten_b', id_b)['revision'], 1)
        self.assertNotEqual(
            self.store.list_history('ten_a')[0]['contractor_id'], id_b)

        # Same generated id may exist independently in two tenants.
        seq_a = iter(['ctr_' + 'a' * 24])
        seq_b = iter(['ctr_' + 'a' * 24])
        store_a = PilotContractorRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: next(seq_a))
        store_b = PilotContractorRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: next(seq_b))
        rec_a = store_a.create_contractor(
            'ten_x', company_label='Example Same Id',
            trade_label='Example Trade', site_label='Example Site',
            compliance_label='Example Compliance', engagement_start=_dt(T0),
            engagement_end=_dt(T0 + 3600), actor='synthetic@example.invalid')
        rec_b = store_b.create_contractor(
            'ten_y', company_label='Example Same Id',
            trade_label='Example Trade', site_label='Example Site',
            compliance_label='Example Compliance', engagement_start=_dt(T0),
            engagement_end=_dt(T0 + 3600), actor='synthetic@example.invalid')
        self.assertEqual(rec_a['contractor_id'], rec_b['contractor_id'])

    def test_persistence_reopen_triggers_schema_ids_and_import_hygiene(self):
        raw_path = self.root / 'durable' / 'contractors.sqlite3'
        store = PilotContractorRegistry(
            raw_path, now=lambda: T0,
            id_generator=lambda prefix: next(self.ids))
        created = store.create_contractor(
            'ten_a', company_label='Example Durable Company',
            trade_label='Example Durable Trade', site_label='Example Durable Site',
            compliance_label='Example Durable Compliance',
            engagement_start=_dt(T0 - 60), engagement_end=_dt(T0 + 3600),
            actor='synthetic@example.invalid')
        cid = created['contractor_id']
        active = store.activate_contractor(
            'ten_a', cid, actor='synthetic@example.invalid', at=T0 + 10)
        closed = store.close_contractor(
            'ten_a', cid, actor='synthetic@example.invalid',
            reason='Synthetic close', at=T0 + 20)
        other = store.create_contractor(
            'ten_b', company_label='Example Durable Invited',
            trade_label='Example Trade', site_label='Example Site',
            compliance_label='Example Compliance',
            engagement_start=_dt(T0), engagement_end=_dt(T0 + 3600),
            actor='synthetic@example.invalid')
        store.close()
        self.assertEqual(stat.S_IMODE(raw_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(raw_path.parent.stat().st_mode), 0o700)
        with sqlite3.connect(raw_path) as db:
            columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({CONTRACTORS_TABLE})')}
            event_columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({CONTRACTOR_EVENTS_TABLE})')}
            raw_bytes = raw_path.read_bytes()
        self.assertTrue({
            'company_label', 'company_key', 'trade_label', 'trade_key',
            'site_label', 'site_key', 'compliance_label', 'engagement_start',
            'engagement_end', 'status', 'revision', 'created_by', 'created_at',
            'updated_by', 'updated_at', 'status_changed_by',
            'status_changed_at'} <= columns)
        self.assertIn('detail', event_columns)
        lowered = {column.lower() for column in columns | event_columns}
        for fragment in ('email', 'phone', 'address', 'password', 'token',
                         'secret', 'customer', 'price', 'cost', 'currency',
                         'licence_number', 'insurance_number', 'identity',
                         'passport', 'tax'):
            self.assertFalse(any(fragment in column for column in lowered),
                             fragment)
        self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)

        with sqlite3.connect(raw_path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {CONTRACTORS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {CONTRACTORS_TABLE} SET company_label=?'
                    ' WHERE contractor_id=?', ('Tampered', cid))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {CONTRACTORS_TABLE} SET status=?, revision=revision+1,'
                    ' status_changed_by=?, status_changed_at=?'
                    ' WHERE contractor_id=?', ('active', 'x', _iso(T0), cid))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {CONTRACTORS_TABLE} SET status=?, revision=revision+1,'
                    ' status_changed_by=?, status_changed_at=?'
                    ' WHERE contractor_id=?', ('suspended', 'x', _iso(T0),
                                               other['contractor_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {CONTRACTORS_TABLE} SET status=?, revision=revision+1,'
                    ' status_changed_by=?, status_changed_at=?'
                    ' WHERE contractor_id=?', ('active', None, None,
                                               other['contractor_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {CONTRACTORS_TABLE} SET engagement_end=?'
                    ' WHERE contractor_id=?', (_iso(T0 + 9999),
                                               other['contractor_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {CONTRACTOR_EVENTS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {CONTRACTOR_EVENTS_TABLE} SET actor=?', ('x',))

        reopened = PilotContractorRegistry(raw_path, now=lambda: T0)
        try:
            got = reopened.get_contractor('ten_a', cid)
            self.assertEqual(
                (got['status'], got['revision'], got['status_changed_by'],
                 got['status_changed_at'], got['engagement_start'],
                 got['engagement_end']),
                ('closed', 3, 'synthetic@example.invalid', _iso(T0 + 20),
                 _iso(T0 - 60), _iso(T0 + 3600)))
            self.assertEqual(
                [row['action'] for row in reopened.list_history('ten_a')],
                ['created', 'status_changed', 'status_changed'])
            self.assertEqual(
                reopened.get_contractor('ten_b', other['contractor_id'])
                ['status'], 'invited')

            collision_ids = iter([
                'ctr_' + 'a' * 24, 'ctr_' + 'a' * 24, 'ctr_' + 'b' * 24])
            colliding = PilotContractorRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda prefix: next(collision_ids))
            first_c = colliding.create_contractor(
                'ten_c', company_label='Example Collision One',
                trade_label='Example Trade', site_label='Example Site',
                compliance_label='Example Compliance', engagement_start=_dt(T0),
                engagement_end=_dt(T0 + 60), actor='synthetic@example.invalid')
            second_c = colliding.create_contractor(
                'ten_c', company_label='Example Collision Two',
                trade_label='Example Trade', site_label='Example Site',
                compliance_label='Example Compliance', engagement_start=_dt(T0),
                engagement_end=_dt(T0 + 60), actor='synthetic@example.invalid')
            self.assertEqual(first_c['contractor_id'], 'ctr_' + 'a' * 24)
            self.assertEqual(second_c['contractor_id'], 'ctr_' + 'b' * 24)
            exhausted = PilotContractorRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda prefix: 'ctr_' + 'c' * 24)
            exhausted.create_contractor(
                'ten_e', company_label='Example Exhausted One',
                trade_label='Example Trade', site_label='Example Site',
                compliance_label='Example Compliance', engagement_start=_dt(T0),
                engagement_end=_dt(T0 + 60), actor='synthetic@example.invalid')
            with self.assertRaises(ContractorStorageError):
                exhausted.create_contractor(
                    'ten_e', company_label='Example Exhausted Two',
                    trade_label='Example Trade', site_label='Example Site',
                    compliance_label='Example Compliance',
                    engagement_start=_dt(T0), engagement_end=_dt(T0 + 60),
                    actor='synthetic@example.invalid')
            with self.assertRaises(ContractorValidationError):
                PilotContractorRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=lambda prefix: 'bad-id').create_contractor(
                        'ten_e', company_label='Example Bad Gen',
                        trade_label='Example Trade', site_label='Example Site',
                        compliance_label='Example Compliance',
                        engagement_start=_dt(T0), engagement_end=_dt(T0 + 60),
                        actor='synthetic@example.invalid')
            bad_clock = PilotContractorRegistry(
                ':memory:', id_generator=lambda prefix: 'ctr_' + 'd' * 24)
            bad_clock._now = lambda: 1 / 0
            with self.assertRaises(ContractorValidationError):
                bad_clock.create_contractor(
                    'ten_e', company_label='Example Bad Clock',
                    trade_label='Example Trade', site_label='Example Site',
                    compliance_label='Example Compliance',
                    engagement_start=_dt(T0), engagement_end=_dt(T0 + 60),
                    actor='synthetic@example.invalid')
        finally:
            reopened.close()

        # Pure-stdlib/SQLite imports only; no network/email/external hooks.
        source = Path(contractors_mod.__file__).read_text(encoding='utf-8')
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
        self.assertIn('caller-supplied and unverified', source)
        self.assertIn('not evidence of real company identity', source)


if __name__ == '__main__':
    unittest.main()
