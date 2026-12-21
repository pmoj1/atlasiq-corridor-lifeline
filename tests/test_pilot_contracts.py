"""A354 deterministic synthetic tests for the pilot contract registry backend.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/actor/contract/term/notice/document-label fixtures only. No
real customers, prices, contracts, document bytes, network/provider/email/
deployment calls or secrets are used.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_contracts import (
    CONTRACTS_TABLE,
    CONTRACT_ID_PATTERN,
    DOCUMENT_LABEL_PATTERN,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    LIFECYCLE_STATUSES,
    MAX_DOCUMENT_REFERENCES,
    MAX_RENEWAL_NOTICE_DAYS,
    NAME_PATTERN,
    RAW_STATES,
    PilotContractRegistry,
    ContractError,
    ContractNotFoundError,
    ContractStateError,
    ContractStorageError,
    ContractValidationError,
    renewal_due_at,
)

T0 = 1_800_000_000.0
D = 86400.0
TENANT_A = 'ten_a354_alpha'
TENANT_B = 'ten_a354_bravo'
TENANT_C = 'ten_a354_charlie'
CONTRACT_ID_ONE = 'ctr_' + '0' * 23 + '1'
SECRET_SENTINEL = 'SYNTHETIC-A354-SECRET-2b61'
CONTRACT_RE = re.compile(CONTRACT_ID_PATTERN)
CONTRACT_KEYS = {
    'contract_id', 'tenant_id', 'name', 'status', 'is_expired',
    'is_renewal_due', 'term_start', 'term_end', 'renewal_notice_days',
    'renewal_due_at', 'document_references', 'created_at', 'created_by',
    'activated_at', 'activated_by', 'terminated_at', 'terminated_by',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'contract_id', 'action', 'actor', 'at',
    'detail',
}


class ContractBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'contracts.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'ctr_%024x' % self._sequence

        self.registry = PilotContractRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, name='pilot_agreement_synthetic_001', *,
               tenant=TENANT_A, term_start=T0, term_end=T0 + 90 * D,
               notice=30, references=None, actor='tenant-admin-actor'):
        return self.registry.create_contract(
            tenant, name, term_start=term_start, term_end=term_end,
            renewal_notice_days=notice, actor=actor,
            document_references=references)

    def activate(self, contract_id, *, actor='tenant-admin-activator',
                 tenant=TENANT_A):
        return self.registry.activate_contract(
            tenant, contract_id, actor=actor)

    def terminate(self, contract_id, *, actor='tenant-admin-terminator',
                  tenant=TENANT_A):
        return self.registry.terminate_contract(
            tenant, contract_id, actor=actor)

    def db_dump(self):
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'")]
            rows = {}
            for table in tables:
                rows[table] = db.execute(
                    'SELECT * FROM ' + table).fetchall()
        return tables, json.dumps(rows).lower()


class ContractLifecycleTests(ContractBase):
    def test_create_contract_fields_document_labels_events_and_exact_keys(self):
        created = self.create(
            name='pilot_agreement_synthetic_001',
            term_start=T0, term_end=T0 + 90 * D, notice=30,
            references=['order_form_reference_label', 'msa_reference_label'])
        self.assertEqual(set(created), CONTRACT_KEYS)
        self.assertRegex(created['contract_id'], CONTRACT_RE)
        self.assertEqual(created['contract_id'], CONTRACT_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['name'], 'pilot_agreement_synthetic_001')
        self.assertEqual(created['status'], 'draft')
        self.assertIs(created['is_expired'], False)
        self.assertIs(created['is_renewal_due'], False)
        self.assertEqual(created['term_start'], T0)
        self.assertEqual(created['term_end'], T0 + 90 * D)
        self.assertEqual(created['renewal_notice_days'], 30)
        self.assertEqual(created['renewal_due_at'], T0 + 60 * D)
        self.assertEqual(created['document_references'],
                         ['msa_reference_label', 'order_form_reference_label'])
        self.assertEqual(created['created_at'], T0)
        self.assertEqual(created['created_by'], 'tenant-admin-actor')
        for field in ('activated_at', 'activated_by', 'terminated_at',
                      'terminated_by'):
            self.assertIsNone(created[field], field)
        for forbidden in ('price', 'currency', 'cost', 'billing', 'customer',
                          'secret', 'password', 'token', 'document_bytes',
                          'content'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual(self.registry.get_contract(
            TENANT_A, created['contract_id']), created)
        self.assertEqual(self.registry.list_contracts(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_contract(
            TENANT_A, 'ctr_' + 'f' * 24))
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['contract_id'], CONTRACT_ID_ONE)
        self.assertEqual(event['action'], 'contract_created')
        self.assertEqual(event['actor'], 'tenant-admin-actor')
        self.assertEqual(event['at'], T0)
        self.assertEqual(event['detail'], {
            'term_start': T0,
            'term_end': T0 + 90 * D,
            'renewal_notice_days': 30,
            'renewal_due_at': T0 + 60 * D,
            'document_reference_count': 2,
        })
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'contracts.sqlite3'})
        self.assertEqual(renewal_due_at(T0 + 90 * D, 30), T0 + 60 * D)
        self.assertEqual(renewal_due_at(T0 + 90 * D, 0), T0 + 90 * D)
        self.assertEqual(set(LIFECYCLE_STATUSES),
                         {'draft', 'active', 'expired', 'terminated'})
        self.assertEqual(set(RAW_STATES),
                         {'draft', 'active', 'terminated'})
        self.assertEqual(set(EVENT_ACTIONS), {
            'contract_created', 'contract_activated', 'contract_terminated'})
        self.assertTrue(re.fullmatch(NAME_PATTERN,
                                     'pilot_agreement_synthetic_001'))
        self.assertTrue(re.fullmatch(DOCUMENT_LABEL_PATTERN,
                                     'msa_reference_label'))

        # Omitted references default to an empty label list; no name needed.
        self.advance(1)
        second = self.create(
            name='no_docs_contract', term_start=T0 + 10, term_end=T0 + 20,
            notice=0, references=None)
        self.assertEqual(second['contract_id'], 'ctr_' + '0' * 23 + '2')
        self.assertEqual(second['document_references'], [])
        self.assertEqual(second['renewal_due_at'], T0 + 20)
        self.assertEqual(second['status'], 'draft')
        self.assertEqual(
            [item['name'] for item in self.registry.list_contracts(
                TENANT_A)['items']],
            ['no_docs_contract', 'pilot_agreement_synthetic_001'])
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(
            self.registry.list_events(TENANT_A)['items'][1]['detail'][
                'document_reference_count'], 0)
        self.assertEqual(self.registry.list_contracts(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_C),
                         {'items': [], 'count': 0})

    def test_draft_activate_terminate_lifecycle_idempotent_and_errors(self):
        first = self.create(
            name='alpha_lifecycle_contract', term_start=T0,
            term_end=T0 + 10 * D, notice=5,
            references=['msa_reference_label'])
        contract_id = first['contract_id']
        activated = self.activate(contract_id, actor='tenant-admin-activator')
        self.assertEqual(activated['status'], 'active')
        self.assertIs(activated['is_expired'], False)
        self.assertIs(activated['is_renewal_due'], False)
        self.assertEqual(activated['activated_at'], T0)
        self.assertEqual(activated['activated_by'], 'tenant-admin-activator')
        events = self.registry.list_events(TENANT_A)
        self.assertEqual([item['action'] for item in events['items']],
                         ['contract_created', 'contract_activated'])
        self.assertEqual(events['items'][1]['actor'],
                         'tenant-admin-activator')
        self.assertEqual(events['items'][1]['detail'],
                         {'previous_status': 'draft'})
        with self.assertRaises(ContractStateError) as caught:
            self.activate(contract_id, actor='other')
        self.assertEqual(str(caught.exception), 'Contract is not in draft')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)

        self.advance(100)
        terminated = self.terminate(
            contract_id, actor='tenant-admin-terminator')
        self.assertEqual(terminated['status'], 'terminated')
        self.assertIs(terminated['is_expired'], False)
        self.assertIs(terminated['is_renewal_due'], False)
        self.assertEqual(terminated['terminated_at'], T0 + 100)
        self.assertEqual(terminated['terminated_by'],
                         'tenant-admin-terminator')
        self.assertEqual(terminated['activated_at'], T0)
        self.assertEqual(terminated['activated_by'], 'tenant-admin-activator')
        events = self.registry.list_events(TENANT_A)
        self.assertEqual([item['action'] for item in events['items']],
                         ['contract_created', 'contract_activated',
                          'contract_terminated'])
        self.assertEqual(events['items'][2]['actor'],
                         'tenant-admin-terminator')
        self.assertEqual(events['items'][2]['at'], T0 + 100)
        self.assertEqual(events['items'][2]['detail'],
                         {'previous_status': 'active'})
        repeated = self.terminate(contract_id, actor='different-actor')
        self.assertEqual(repeated, terminated)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        with self.assertRaises(ContractStateError) as caught:
            self.activate(contract_id)
        self.assertEqual(str(caught.exception), 'Contract is terminated')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)

        draft_terminated = self.create(
            name='draft_terminated_contract', term_start=T0 + 100,
            term_end=T0 + 200, notice=0)
        end_draft = self.terminate(
            draft_terminated['contract_id'], actor='draft-terminator')
        self.assertEqual(end_draft['status'], 'terminated')
        self.assertIsNone(end_draft['activated_at'])
        self.assertIsNone(end_draft['activated_by'])
        self.assertEqual(end_draft['terminated_at'], T0 + 100)
        self.assertEqual(end_draft['terminated_by'], 'draft-terminator')
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, contract_id=draft_terminated['contract_id']
            )['items'][1]['detail'], {'previous_status': 'draft'})
        with self.assertRaises(ContractStateError) as caught:
            self.activate(draft_terminated['contract_id'])
        self.assertEqual(str(caught.exception), 'Contract is terminated')

        lapsed_draft = self.create(
            name='lapsed_draft_contract', term_start=T0 + 100,
            term_end=T0 + 110, notice=0)
        self.advance(10)
        self.assertEqual(self.registry.get_contract(
            TENANT_A, lapsed_draft['contract_id'])['status'], 'draft')
        self.assertIs(self.registry.get_contract(
            TENANT_A, lapsed_draft['contract_id'])['is_expired'], False)
        with self.assertRaises(ContractStateError) as caught:
            self.activate(lapsed_draft['contract_id'])
        self.assertEqual(str(caught.exception),
                         'Contract term has already ended')
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, contract_id=lapsed_draft['contract_id'])['count'], 1)
        ended_draft = self.terminate(lapsed_draft['contract_id'])
        self.assertEqual(ended_draft['status'], 'terminated')
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, contract_id=lapsed_draft['contract_id']
            )['items'][1]['detail'], {'previous_status': 'draft'})

        expired_active = self.create(
            name='expired_active_contract', term_start=T0 + 110,
            term_end=T0 + 120, notice=0)
        active = self.activate(expired_active['contract_id'])
        self.assertEqual(active['status'], 'active')
        self.advance(10)
        expired = self.registry.get_contract(
            TENANT_A, expired_active['contract_id'])
        self.assertEqual(expired['status'], 'expired')
        self.assertIs(expired['is_expired'], True)
        self.assertIs(expired['is_renewal_due'], False)
        with self.assertRaises(ContractStateError) as caught:
            self.activate(expired_active['contract_id'])
        self.assertEqual(str(caught.exception),
                         'Contract has already expired')
        with self.assertRaises(ContractStateError) as caught:
            self.terminate(expired_active['contract_id'])
        self.assertEqual(str(caught.exception),
                         'Contract has already expired')
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, contract_id=expired_active['contract_id'])['count'], 2)
        self.assertEqual(self.registry.get_contract(
            TENANT_A, expired_active['contract_id']), expired)

    def test_expiry_and_renewal_due_detection_exact_boundaries_and_clock(self):
        created = self.create(
            name='renewal_tracking_contract', term_start=T0,
            term_end=T0 + 30 * D, notice=7, references=[])
        contract_id = created['contract_id']
        due_at = T0 + 23 * D
        self.assertEqual(created['renewal_due_at'], due_at)
        activated = self.activate(contract_id)
        self.assertEqual(activated['status'], 'active')
        self.assertIs(activated['is_expired'], False)
        self.assertIs(activated['is_renewal_due'], False)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, renewal_due=True)['count'], 0)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, renewal_due=False)['count'], 1)

        self.advance(23 * D - 1)
        before_due = self.registry.get_contract(TENANT_A, contract_id)
        self.assertEqual(before_due['status'], 'active')
        self.assertIs(before_due['is_renewal_due'], False)
        self.assertIs(before_due['is_expired'], False)
        self.advance(1)
        due = self.registry.get_contract(TENANT_A, contract_id)
        self.assertEqual(self.clock[0], due_at)
        self.assertEqual(due['status'], 'active')
        self.assertIs(due['is_renewal_due'], True)
        self.assertIs(due['is_expired'], False)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, renewal_due=True)['count'], 1)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, renewal_due=False)['count'], 0)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, status='active')['count'], 1)
        self.advance(7 * D - 1)
        last_active_second = self.registry.get_contract(TENANT_A, contract_id)
        self.assertEqual(last_active_second['status'], 'active')
        self.assertIs(last_active_second['is_renewal_due'], True)
        self.assertIs(last_active_second['is_expired'], False)
        self.advance(1)
        expired = self.registry.get_contract(TENANT_A, contract_id)
        self.assertEqual(self.clock[0], T0 + 30 * D)
        self.assertEqual(expired['status'], 'expired')
        self.assertIs(expired['is_expired'], True)
        self.assertIs(expired['is_renewal_due'], False)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, status='expired')['count'], 1)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, status='active')['count'], 0)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, renewal_due=True)['count'], 0)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, renewal_due=False)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)

        # Notice days 0: due instant equals term_end, so expired takes precedence.
        self.advance(30 * D)
        zero_notice = self.create(
            name='zero_notice_contract', term_start=self.clock[0],
            term_end=self.clock[0] + 100, notice=0)
        self.assertEqual(zero_notice['renewal_due_at'],
                         zero_notice['term_end'])
        self.activate(zero_notice['contract_id'])
        self.advance(99)
        near = self.registry.get_contract(TENANT_A, zero_notice['contract_id'])
        self.assertEqual(near['status'], 'active')
        self.assertIs(near['is_renewal_due'], False)
        self.assertIs(near['is_expired'], False)
        self.advance(1)
        gone = self.registry.get_contract(TENANT_A, zero_notice['contract_id'])
        self.assertEqual(gone['status'], 'expired')
        self.assertIs(gone['is_expired'], True)
        self.assertIs(gone['is_renewal_due'], False)
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, contract_id=zero_notice['contract_id'])['count'], 2)

        # Notice period longer than term makes an unexpired active contract
        # renewal-due immediately; terminating it clears renewal-due.
        long_notice = self.create(
            name='long_notice_contract', term_start=self.clock[0],
            term_end=self.clock[0] + D, notice=2)
        self.assertEqual(long_notice['renewal_due_at'],
                         long_notice['term_end'] - 2 * D)
        activated_long = self.activate(long_notice['contract_id'])
        self.assertEqual(activated_long['status'], 'active')
        self.assertIs(activated_long['is_renewal_due'], True)
        self.assertIs(activated_long['is_expired'], False)
        terminated_long = self.terminate(long_notice['contract_id'])
        self.assertEqual(terminated_long['status'], 'terminated')
        self.assertIs(terminated_long['is_renewal_due'], False)
        self.assertIs(terminated_long['is_expired'], False)

        # Draft records never report expired/renewal-due even past term_end.
        draft_past = self.create(
            name='draft_past_term_contract', term_start=self.clock[0] - 10,
            term_end=self.clock[0] - 5, notice=0)
        self.assertEqual(draft_past['status'], 'draft')
        self.assertIs(draft_past['is_expired'], False)
        self.assertIs(draft_past['is_renewal_due'], False)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, renewal_due=True)['count'], 0)

    def test_list_filters_pagination_ordering_and_validation(self):
        c1 = self.create(
            name='gamma_contract', term_start=T0, term_end=T0 + 100 * D,
            notice=10)
        self.activate(c1['contract_id'])
        self.advance(1)
        c2 = self.create(
            name='alpha_contract', term_start=T0 + 1,
            term_end=T0 + 1 + 5 * D, notice=2)
        self.activate(c2['contract_id'])
        self.advance(1)
        c3 = self.create(
            name='beta_contract', term_start=T0 + 2,
            term_end=T0 + 2 + 5 * D, notice=2)
        self.terminate(c3['contract_id'])
        self.advance(1)
        c4 = self.create(
            name='delta_contract', term_start=T0 + 3,
            term_end=T0 + 3 + D, notice=0)
        self.activate(c4['contract_id'])
        self.clock[0] = T0 + 1 + 3 * D

        listing = self.registry.list_contracts(TENANT_A)
        self.assertEqual(listing['count'], 4)
        self.assertEqual([item['name'] for item in listing['items']],
                         ['delta_contract', 'beta_contract',
                          'alpha_contract', 'gamma_contract'])
        self.assertEqual([item['status'] for item in listing['items']],
                         ['expired', 'terminated', 'active', 'active'])
        active_page = self.registry.list_contracts(TENANT_A, status='active')
        self.assertEqual(active_page['count'], 2)
        self.assertEqual([item['name'] for item in active_page['items']],
                         ['alpha_contract', 'gamma_contract'])
        self.assertIs(active_page['items'][0]['is_renewal_due'], True)
        self.assertIs(active_page['items'][1]['is_renewal_due'], False)
        expired_page = self.registry.list_contracts(TENANT_A, status='expired')
        self.assertEqual(expired_page['count'], 1)
        self.assertEqual(expired_page['items'][0]['name'], 'delta_contract')
        terminated_page = self.registry.list_contracts(
            TENANT_A, status='terminated')
        self.assertEqual(terminated_page['count'], 1)
        self.assertEqual(terminated_page['items'][0]['name'], 'beta_contract')
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, status='draft')['count'], 0)
        due_page = self.registry.list_contracts(TENANT_A, renewal_due=True)
        self.assertEqual(due_page['count'], 1)
        self.assertEqual(due_page['items'][0]['name'], 'alpha_contract')
        not_due = self.registry.list_contracts(TENANT_A, renewal_due=False)
        self.assertEqual([item['name'] for item in not_due['items']],
                         ['delta_contract', 'beta_contract', 'gamma_contract'])
        self.assertEqual(
            self.registry.list_contracts(
                TENANT_A, status='active', renewal_due=False)['count'], 1)
        self.assertEqual(
            self.registry.list_contracts(
                TENANT_A, status='expired', renewal_due=True)['count'], 0)
        page = self.registry.list_contracts(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['name'], 'beta_contract')
        tail = self.registry.list_contracts(TENANT_A, limit=2, offset=2)
        self.assertEqual([item['name'] for item in tail['items']],
                         ['alpha_contract', 'gamma_contract'])
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, offset=10)['count'], 0)
        self.assertEqual(
            self.registry.list_contracts(TENANT_A, limit=500)['count'], 4)
        self.assertEqual(self.registry.list_contracts(TENANT_C),
                         {'items': [], 'count': 0})

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 8)
        self.assertEqual([item['action'] for item in events['items']],
                         ['contract_created', 'contract_activated',
                          'contract_created', 'contract_activated',
                          'contract_created', 'contract_terminated',
                          'contract_created', 'contract_activated'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_events(
                TENANT_A, contract_id=c2['contract_id'])['items']],
            ['contract_created', 'contract_activated'])
        event_page = self.registry.list_events(TENANT_A, limit=3, offset=2)
        self.assertEqual(event_page['count'], 3)
        self.assertEqual([item['action'] for item in event_page['items']],
                         ['contract_created', 'contract_activated',
                          'contract_created'])
        self.assertEqual(
            {item['contract_id'] for item in event_page['items'][:2]},
            {c2['contract_id']})
        event_tail = self.registry.list_events(TENANT_A, limit=2, offset=7)
        self.assertEqual(event_tail['count'], 1)
        self.assertEqual(event_tail['items'][0]['contract_id'],
                         c4['contract_id'])
        self.assertEqual(
            self.registry.list_events(TENANT_A, offset=100)['count'], 0)
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, contract_id='ctr_' + 'e' * 24)['count'], 0)

        for bad in (
                {'status': 'unknown'}, {'status': SECRET_SENTINEL},
                {'status': True}, {'status': 123}, {'status': ''},
                {'renewal_due': 'true'}, {'renewal_due': 1},
                {'renewal_due': 0}, {'renewal_due': []},
                {'renewal_due': SECRET_SENTINEL}, {'limit': 0},
                {'limit': 501}, {'limit': True}, {'limit': '1'},
                {'offset': -1}, {'offset': 100001}, {'offset': False}):
            with self.assertRaises(ContractValidationError) as caught:
                self.registry.list_contracts(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                    {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                    {'offset': False}):
            with self.assertRaises(ContractValidationError) as caught:
                self.registry.list_events(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('bad', 'CTR_' + '0' * 24, 'ctr_' + 'g' * 24,
                       'ctr_' + '0' * 23, 'ctr_' + '0' * 25,
                       SECRET_SENTINEL + ' '):
            for operation in (
                    lambda: self.registry.get_contract(TENANT_A, bad_id),
                    lambda: self.registry.list_events(
                        TENANT_A, contract_id=bad_id)):
                with self.assertRaises(ContractValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'contract_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))


class ContractIsolationValidationAndDurabilityTests(ContractBase):
    def test_tenant_isolation_same_names_ids_events_and_generic_not_found(self):
        campaign_a = self.create(
            name='shared_contract', tenant=TENANT_A, term_start=T0,
            term_end=T0 + 100 * D, notice=5,
            references=['msa_reference_label'], actor='a-actor')
        campaign_b = self.create(
            name='shared_contract', tenant=TENANT_B, term_start=T0,
            term_end=T0 + 50 * D, notice=2,
            references=['consent_reference_label'], actor='b-actor')
        self.assertNotEqual(campaign_a['contract_id'],
                            campaign_b['contract_id'])
        self.assertEqual(self.registry.get_contract(
            TENANT_A, campaign_a['contract_id']), campaign_a)
        self.assertEqual(self.registry.get_contract(
            TENANT_B, campaign_b['contract_id']), campaign_b)
        self.assertIsNone(self.registry.get_contract(
            TENANT_B, campaign_a['contract_id']))
        self.assertIsNone(self.registry.get_contract(
            TENANT_A, campaign_b['contract_id']))
        self.assertEqual(
            [item['contract_id'] for item in self.registry.list_contracts(
                TENANT_A)['items']], [campaign_a['contract_id']])
        self.assertEqual(
            [item['contract_id'] for item in self.registry.list_contracts(
                TENANT_B)['items']], [campaign_b['contract_id']])
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        activated_a = self.activate(campaign_a['contract_id'], tenant=TENANT_A)
        self.assertEqual(activated_a['status'], 'active')
        self.assertEqual(self.registry.get_contract(
            TENANT_B, campaign_b['contract_id']), campaign_b)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        for operation in (
                lambda: self.registry.activate_contract(
                    TENANT_B, campaign_a['contract_id'], actor='b-actor'),
                lambda: self.registry.terminate_contract(
                    TENANT_B, campaign_a['contract_id'], actor='b-actor'),
                lambda: self.registry.activate_contract(
                    TENANT_A, 'ctr_' + 'f' * 24, actor='a-actor'),
                lambda: self.registry.terminate_contract(
                    TENANT_A, 'ctr_' + 'f' * 24, actor='a-actor')):
            with self.assertRaises(ContractNotFoundError) as caught:
                operation()
            message = str(caught.exception)
            self.assertEqual(message, 'Contract not found')
            for forbidden in (campaign_a['contract_id'],
                              campaign_b['contract_id'], 'ctr_' + 'f' * 24,
                              TENANT_A, TENANT_B, 'a-actor', 'b-actor'):
                self.assertNotIn(forbidden, message)
        self.assertEqual(
            self.registry.get_contract(TENANT_A, campaign_a['contract_id']),
            activated_a)
        self.assertEqual(self.registry.get_contract(
            TENANT_B, campaign_b['contract_id']), campaign_b)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        fixed_id = 'ctr_' + 'c' * 24
        shared = PilotContractRegistry(
            self.path, now=lambda: self.clock[0], id_generator=lambda: fixed_id)
        self.addCleanup(shared.close)
        shared_a = shared.create_contract(
            TENANT_A, 'shared_id_contract', term_start=T0,
            term_end=T0 + 10 * D, renewal_notice_days=1, actor='a-actor',
            document_references=['order_form_reference_label'])
        shared_b = shared.create_contract(
            TENANT_B, 'shared_id_contract', term_start=T0,
            term_end=T0 + 20 * D, renewal_notice_days=2, actor='b-actor')
        self.assertEqual(shared_a['contract_id'], fixed_id)
        self.assertEqual(shared_b['contract_id'], fixed_id)
        shared.activate_contract(TENANT_A, fixed_id, actor='a-actor')
        self.assertEqual(shared.get_contract(TENANT_A, fixed_id)['status'],
                         'active')
        self.assertEqual(shared.get_contract(TENANT_B, fixed_id)['status'],
                         'draft')
        shared.terminate_contract(TENANT_A, fixed_id, actor='a-actor')
        self.assertEqual(shared.get_contract(TENANT_A, fixed_id)['status'],
                         'terminated')
        self.assertEqual(shared.get_contract(TENANT_B, fixed_id)['status'],
                         'draft')
        self.assertEqual(shared.get_contract(TENANT_B, fixed_id),
                         shared_b)
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_A, contract_id=fixed_id)['items']],
            ['contract_created', 'contract_activated', 'contract_terminated'])
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_B, contract_id=fixed_id)['items']],
            ['contract_created'])
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in shared.list_events(TENANT_A)['items']))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in shared.list_events(TENANT_B)['items']))
        self.assertEqual(shared.get_contract(
            TENANT_A, campaign_a['contract_id']), activated_a)
        self.assertEqual(shared.get_contract(
            TENANT_B, campaign_b['contract_id']), campaign_b)

    def test_validation_secret_free_errors_no_secret_storage_and_unknown_kwargs(self):
        valid_args = dict(
            name='pilot_agreement_synthetic_001', term_start=T0,
            term_end=T0 + 90 * D, renewal_notice_days=30,
            actor='tenant-admin-actor')
        bad_tenants = (
            None, '', 123, 'bad tenant ' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 201, 'bad\t' + SECRET_SENTINEL)
        for bad in bad_tenants:
            with self.assertRaises(ContractValidationError) as caught:
                self.registry.create_contract(bad, **valid_args)
            self.assertEqual(str(caught.exception), 'tenant_id is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_names = (
            None, '', 123, 'Contract_Name', 'contract name',
            'bad\n' + SECRET_SENTINEL, SECRET_SENTINEL, 'x' * 65,
            '1contract', 'bad/slash')
        for bad in bad_names:
            with self.assertRaises(ContractValidationError) as caught:
                self.create(name=bad)
            self.assertEqual(str(caught.exception), 'name is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_actors = (
            None, '', 123, '   ', 'bad\n' + SECRET_SENTINEL,
            'y' * 255, SECRET_SENTINEL + ' ')
        for bad in bad_actors:
            with self.assertRaises(ContractValidationError) as caught:
                self.create(actor=bad)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for field in ('term_start', 'term_end'):
            for bad in (None, True, False, '1800000100', float('inf'),
                        float('nan'), [T0], SECRET_SENTINEL):
                kwargs = dict(
                    term_start=T0, term_end=T0 + 100, notice=0)
                kwargs[field] = bad
                with self.assertRaises(ContractValidationError) as caught:
                    self.create(**kwargs)
                self.assertEqual(str(caught.exception),
                                 field + ' must be a finite number')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for start, end in ((T0, T0), (T0 + 10, T0), (T0, T0 - 1)):
            with self.assertRaises(ContractValidationError) as caught:
                self.create(term_start=start, term_end=end)
            self.assertEqual(str(caught.exception),
                             'term_end must be after term_start')
        for bad in (None, True, False, -1, 1.5, '30',
                    MAX_RENEWAL_NOTICE_DAYS + 1, [1], SECRET_SENTINEL):
            with self.assertRaises(ContractValidationError) as caught:
                self.create(notice=bad)
            self.assertEqual(
                str(caught.exception),
                'renewal_notice_days must be an integer from 0 to %d'
                % MAX_RENEWAL_NOTICE_DAYS)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_refs in ({'label': 'x'}, 'label', 123):
            with self.assertRaises(ContractValidationError) as caught:
                self.create(references=bad_refs)
            self.assertEqual(
                str(caught.exception),
                'document_references must be a list of unique labels')
        too_many = ['label_%03d' % index
                    for index in range(MAX_DOCUMENT_REFERENCES + 1)]
        with self.assertRaises(ContractValidationError) as caught:
            self.create(references=too_many)
        self.assertEqual(str(caught.exception),
                         'document_references contains too many entries')
        with self.assertRaises(ContractValidationError) as caught:
            self.create(references=['msa_reference_label',
                                    'msa_reference_label'])
        self.assertEqual(str(caught.exception),
                         'document_references contains duplicate entries')
        bad_labels = (
            '', 'bad label', 'bad\n' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 129, 123, None,
            'https://example.invalid/doc', 'secret=value', 'bad/slash')
        for bad_label in bad_labels:
            with self.assertRaises(ContractValidationError) as caught:
                self.create(references=[bad_label])
            self.assertEqual(
                str(caught.exception),
                'document_references contains an invalid label')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (None, True, '1800000000', float('inf'),
                    float('nan')):
            with self.assertRaises(ContractValidationError) as caught:
                renewal_due_at(bad, 30)
            self.assertEqual(str(caught.exception),
                             'term_end must be a finite number')
        for bad in (None, True, -1, 3651, '30', SECRET_SENTINEL):
            with self.assertRaises(ContractValidationError) as caught:
                renewal_due_at(T0 + 100, bad)
            self.assertEqual(
                str(caught.exception),
                'renewal_notice_days must be an integer from 0 to %d'
                % MAX_RENEWAL_NOTICE_DAYS)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_contracts(TENANT_A),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_A),
                         {'items': [], 'count': 0})

        created = self.create(references=['msa_reference_label'])
        contract_id = created['contract_id']
        for bad_tenant in bad_tenants:
            for operation in (
                    lambda: self.registry.get_contract(bad_tenant, contract_id),
                    lambda: self.registry.list_contracts(bad_tenant),
                    lambda: self.registry.activate_contract(
                        bad_tenant, contract_id, actor='actor'),
                    lambda: self.registry.terminate_contract(
                        bad_tenant, contract_id, actor='actor'),
                    lambda: self.registry.list_events(bad_tenant)):
                with self.assertRaises(ContractValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'tenant_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_contract_ids = (
            'bad', 'CTR_' + '0' * 24, 'ctr_' + 'g' * 24, 'ctr_' + '0' * 23,
            'ctr_' + '0' * 25, SECRET_SENTINEL + ' ', None, 123)
        for bad_id in bad_contract_ids:
            operations = [
                lambda: self.registry.get_contract(TENANT_A, bad_id),
                lambda: self.registry.activate_contract(
                    TENANT_A, bad_id, actor='actor'),
                lambda: self.registry.terminate_contract(
                    TENANT_A, bad_id, actor='actor'),
            ]
            if bad_id is not None:
                operations.append(
                    lambda: self.registry.list_events(
                        TENANT_A, contract_id=bad_id))
            for operation in operations:
                with self.assertRaises(ContractValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'contract_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in bad_actors:
            for operation in (
                    lambda: self.registry.activate_contract(
                        TENANT_A, contract_id, actor=bad_actor),
                    lambda: self.registry.terminate_contract(
                        TENANT_A, contract_id, actor=bad_actor)):
                with self.assertRaises(ContractValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'actor is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        with self.assertRaises(TypeError):
            self.registry.create_contract(
                TENANT_A, secret=SECRET_SENTINEL, **valid_args)
        with self.assertRaises(TypeError):
            self.registry.create_contract(
                TENANT_A, 'pilot_agreement_synthetic_001', term_start=T0,
                term_end=T0 + D, renewal_notice_days=0, actor='actor',
                document_content=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.get_contract(TENANT_A, contract_id,
                                       secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_contracts(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.activate_contract(
                TENANT_A, contract_id, actor='actor',
                secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.terminate_contract(
                TENANT_A, contract_id, actor='actor',
                secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_events(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            renewal_due_at(T0 + D, 1, secret=SECRET_SENTINEL)
        self.assertEqual(self.registry.get_contract(TENANT_A, contract_id),
                         created)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {CONTRACTS_TABLE, EVENTS_TABLE})
        with sqlite3.connect(self.path) as db:
            columns = []
            for table in tables:
                columns.extend(row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')'))
        forbidden_terms = (
            'secret', 'password', 'token', 'cookie', 'credential', 'api_key',
            'apikey', 'price', 'currency', 'cost', 'billing', 'customer',
            'tier', 'email', 'note', 'reason', 'content', 'bytes')
        for forbidden in forbidden_terms:
            self.assertFalse(any(forbidden in column.lower()
                                 for column in columns))
        for forbidden in ('secret', 'password', 'token', 'cookie',
                          'credential', 'price', 'currency', 'billing',
                          'customer'):
            self.assertNotIn(forbidden, raw)
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('document_content', raw)

    def test_bad_clock_id_generator_duplicate_closed_memory_storage(self):
        with self.assertRaises(ContractValidationError) as caught:
            PilotContractRegistry(self.path, now='not-callable')
        self.assertEqual(str(caught.exception), 'now must be callable')
        with self.assertRaises(ContractValidationError) as caught:
            PilotContractRegistry(self.path, id_generator='not-callable')
        self.assertEqual(str(caught.exception),
                         'id_generator must be callable')

        for bad_now in (None, True, '0', float('inf'), float('nan')):
            store = PilotContractRegistry(
                self.path, now=lambda value=bad_now: value)
            self.addCleanup(store.close)
            for operation in (
                    lambda: store.create_contract(
                        TENANT_A, 'pilot_agreement_synthetic_001',
                        term_start=T0, term_end=T0 + D,
                        renewal_notice_days=0, actor='actor'),
                    lambda: store.get_contract(TENANT_A, CONTRACT_ID_ONE),
                    lambda: store.list_contracts(TENANT_A),
                    lambda: store.activate_contract(
                        TENANT_A, CONTRACT_ID_ONE, actor='actor'),
                    lambda: store.terminate_contract(
                        TENANT_A, CONTRACT_ID_ONE, actor='actor')):
                with self.assertRaises(ContractError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Contract clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_clock():
            raise RuntimeError(SECRET_SENTINEL)

        raising_store = PilotContractRegistry(self.path, now=raising_clock)
        self.addCleanup(raising_store.close)
        with self.assertRaises(ContractError) as caught:
            raising_store.create_contract(
                TENANT_A, 'pilot_agreement_synthetic_001', term_start=T0,
                term_end=T0 + D, renewal_notice_days=0, actor='actor')
        self.assertEqual(str(caught.exception),
                         'Contract clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_contracts(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 0)

        bad_generators = (
            lambda: SECRET_SENTINEL,
            lambda: 123,
            lambda: 'ctr_short',
            lambda: 'CTR_' + 'a' * 24,
            lambda: 'ctr_' + 'g' * 24,
            lambda: 'ctr_' + 'a' * 23,
        )
        for generator in bad_generators:
            store = PilotContractRegistry(
                self.path, now=lambda: T0, id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(ContractError) as caught:
                store.create_contract(
                    TENANT_A, 'pilot_agreement_synthetic_001', term_start=T0,
                    term_end=T0 + D, renewal_notice_days=0, actor='actor')
            self.assertEqual(str(caught.exception),
                             'Contract id generator is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_generator():
            raise RuntimeError(SECRET_SENTINEL)

        raising_gen_store = PilotContractRegistry(
            self.path, now=lambda: T0, id_generator=raising_generator)
        self.addCleanup(raising_gen_store.close)
        with self.assertRaises(ContractError) as caught:
            raising_gen_store.create_contract(
                TENANT_A, 'pilot_agreement_synthetic_001', term_start=T0,
                term_end=T0 + D, renewal_notice_days=0, actor='actor')
        self.assertEqual(str(caught.exception),
                         'Contract id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate_path = self.root / 'duplicate.sqlite3'
        duplicate = PilotContractRegistry(
            duplicate_path, now=lambda: self.clock[0],
            id_generator=lambda: 'ctr_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        first = duplicate.create_contract(
            TENANT_A, 'first_contract', term_start=T0, term_end=T0 + D,
            renewal_notice_days=0, actor='actor')
        self.assertEqual(first['contract_id'], 'ctr_' + 'a' * 24)
        with self.assertRaises(ContractStorageError) as caught:
            duplicate.create_contract(
                TENANT_A, 'second_contract', term_start=T0, term_end=T0 + D,
                renewal_notice_days=0, actor='actor')
        self.assertEqual(str(caught.exception),
                         'Could not allocate contract id')
        self.assertEqual(duplicate.list_contracts(TENANT_A)['count'], 1)
        self.assertEqual(duplicate.list_events(TENANT_A)['count'], 1)
        self.assertIsNone(duplicate.get_contract(
            TENANT_A, 'ctr_' + 'b' * 24))

        closed = PilotContractRegistry(
            self.root / 'closed.sqlite3', now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.create_contract(
                    TENANT_A, 'pilot_agreement_synthetic_001', term_start=T0,
                    term_end=T0 + D, renewal_notice_days=0, actor='actor'),
                lambda: closed.get_contract(TENANT_A, CONTRACT_ID_ONE),
                lambda: closed.list_contracts(TENANT_A),
                lambda: closed.activate_contract(
                    TENANT_A, CONTRACT_ID_ONE, actor='actor'),
                lambda: closed.terminate_contract(
                    TENANT_A, CONTRACT_ID_ONE, actor='actor'),
                lambda: closed.list_events(TENANT_A)):
            with self.assertRaises(ContractStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Contract storage unavailable')

        with PilotContractRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda: 'ctr_' + 'b' * 24) as memory_store:
            stored = memory_store.create_contract(
                TENANT_A, 'memory_contract', term_start=T0,
                term_end=T0 + 100, renewal_notice_days=0, actor='memory-actor',
                document_references=['msa_reference_label'])
            self.assertEqual(stored['contract_id'], 'ctr_' + 'b' * 24)
            self.assertEqual(
                memory_store.get_contract(TENANT_A, stored['contract_id']),
                stored)
            active = memory_store.activate_contract(
                TENANT_A, stored['contract_id'], actor='memory-actor')
            self.assertEqual(active['status'], 'active')
            self.assertEqual(
                memory_store.list_contracts(TENANT_A)['count'], 1)
            self.assertEqual(
                memory_store.list_events(TENANT_A)['count'], 2)
        with self.assertRaises(ContractStorageError):
            memory_store.list_contracts(TENANT_A)

    def test_persistence_reopen_permissions_triggers_and_restart_isolation(self):
        contract_a = self.create(
            name='alpha_contract', tenant=TENANT_A, term_start=T0,
            term_end=T0 + 10 * D, notice=5,
            references=['msa_reference_label'], actor='a-actor')
        active_a = self.activate(contract_a['contract_id'], tenant=TENANT_A,
                                 actor='a-activator')
        contract_b = self.create(
            name='bravo_contract', tenant=TENANT_B, term_start=T0,
            term_end=T0 + 20 * D, notice=2,
            references=['consent_reference_label'], actor='b-actor')
        events_a_before = self.registry.list_events(TENANT_A)
        events_b_before = self.registry.list_events(TENANT_B)
        self.assertEqual(events_a_before['count'], 2)
        self.assertEqual(events_b_before['count'], 1)
        self.registry.close()

        self.advance(10 * D)
        reopened = PilotContractRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda: 'ctr_' + 'b' * 24)
        self.addCleanup(reopened.close)
        persisted_a = reopened.get_contract(TENANT_A, contract_a['contract_id'])
        self.assertEqual(persisted_a['status'], 'expired')
        self.assertIs(persisted_a['is_expired'], True)
        self.assertIs(persisted_a['is_renewal_due'], False)
        self.assertEqual(persisted_a['document_references'],
                         ['msa_reference_label'])
        self.assertEqual(persisted_a['activated_at'], T0)
        self.assertEqual(persisted_a['activated_by'], 'a-activator')
        self.assertEqual(persisted_a['activated_at'],
                         active_a['activated_at'])
        self.assertEqual(reopened.get_contract(
            TENANT_B, contract_b['contract_id']), contract_b)
        self.assertIsNone(reopened.get_contract(
            TENANT_A, contract_b['contract_id']))
        self.assertEqual(reopened.list_events(TENANT_A), events_a_before)
        self.assertEqual(reopened.list_events(TENANT_B), events_b_before)
        with self.assertRaises(ContractStateError) as caught:
            reopened.activate_contract(
                TENANT_A, contract_a['contract_id'], actor='a-actor')
        self.assertEqual(str(caught.exception),
                         'Contract has already expired')
        with self.assertRaises(ContractStateError) as caught:
            reopened.terminate_contract(
                TENANT_A, contract_a['contract_id'], actor='a-actor')
        self.assertEqual(str(caught.exception),
                         'Contract has already expired')
        self.assertEqual(
            reopened.list_events(TENANT_A)['count'], 2)

        fresh = reopened.create_contract(
            TENANT_A, 'fresh_contract', term_start=self.clock[0],
            term_end=self.clock[0] + 100, renewal_notice_days=0,
            actor='fresh-actor')
        self.assertEqual(fresh['contract_id'], 'ctr_' + 'b' * 24)
        self.assertEqual(fresh['status'], 'draft')
        self.assertEqual(reopened.list_contracts(TENANT_A)['count'], 2)
        self.assertEqual(reopened.list_contracts(TENANT_B)['count'], 1)
        self.assertEqual(reopened.get_contract(
            TENANT_B, contract_b['contract_id']), contract_b)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

        before_a = reopened.get_contract(TENANT_A, contract_a['contract_id'])
        before_b = reopened.get_contract(TENANT_B, contract_b['contract_id'])
        before_fresh = reopened.get_contract(TENANT_A, fresh['contract_id'])
        before_events_a = reopened.list_events(TENANT_A)
        before_events_b = reopened.list_events(TENANT_B)
        statements = (
            "UPDATE " + EVENTS_TABLE + " SET actor='tamper'",
            'DELETE FROM ' + EVENTS_TABLE,
            'DELETE FROM ' + CONTRACTS_TABLE,
            "UPDATE " + CONTRACTS_TABLE +
            " SET name='tamper' WHERE tenant_id=? AND contract_id=?",
            "UPDATE " + CONTRACTS_TABLE +
            " SET term_end=term_end+1 WHERE tenant_id=? AND contract_id=?",
            "UPDATE " + CONTRACTS_TABLE +
            " SET activated_by='tamper' WHERE tenant_id=? AND contract_id=?",
            "UPDATE " + CONTRACTS_TABLE +
            " SET raw_state='draft' WHERE tenant_id=? AND contract_id=?",
            "UPDATE " + CONTRACTS_TABLE +
            " SET raw_state='active' WHERE tenant_id=? AND contract_id=?",
        )
        with sqlite3.connect(self.path) as db:
            for statement in statements:
                params = ()
                if 'tenant_id=?' in statement:
                    if "SET raw_state='active'" in statement:
                        params = (TENANT_A, fresh['contract_id'])
                    else:
                        params = (TENANT_A, contract_a['contract_id'])
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, params)
        self.assertEqual(
            reopened.get_contract(TENANT_A, contract_a['contract_id']),
            before_a)
        self.assertEqual(
            reopened.get_contract(TENANT_B, contract_b['contract_id']),
            before_b)
        self.assertEqual(
            reopened.get_contract(TENANT_A, fresh['contract_id']),
            before_fresh)
        self.assertEqual(reopened.list_events(TENANT_A), before_events_a)
        self.assertEqual(reopened.list_events(TENANT_B), before_events_b)
        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {CONTRACTS_TABLE, EVENTS_TABLE})
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('password', raw)
        self.assertNotIn('token', raw)
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'contracts.sqlite3'})
        reopened.close()
        with self.assertRaises(ContractStorageError):
            reopened.list_contracts(TENANT_A)


if __name__ == '__main__':
    unittest.main()
