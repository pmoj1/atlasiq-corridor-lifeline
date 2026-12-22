"""A464 deterministic synthetic tests for pilot escalation contact registry.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic label-only contacts only. No real people, names, emails, phones,
customers, messages, secrets, network or providers are used. Proves bounded
labels/tiers/timeouts, immutable records, append-only events, ordered
escalation chain queries, strict tenant isolation, private persistence/
triggers and fixed secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_escalation_contacts as ec

BASE = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a464_alpha'
TENANT_B = 'ten_a464_bravo'
TENANT_C = 'ten_a464_charlie'
ACTOR = 'synthetic-admin-a464'
SECRET_SENTINEL = 'SYNTHETIC-A464-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
PII_EMAIL = 'person.a464@example.invalid'
PII_PHONE = '+61 400 000 000'
CONTACT_KEYS = {
    'contact_id', 'tenant_id', 'role_label', 'tier', 'channel_label',
    'acknowledgement_timeout_minutes', 'created_at', 'created_by',
    'record_source', 'labels_only', 'synthetic_only', 'real_person_claimed',
    'contact_details_collected', 'message_sent', 'notification_sent',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'contact_id', 'action', 'actor', 'at', 'detail',
}
CONTACT_COLUMNS = {
    'tenant_id', 'contact_id', 'role_label', 'role_key', 'tier',
    'channel_label', 'channel_key', 'acknowledgement_timeout_minutes',
    'created_by', 'created_at',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'contact_id', 'action', 'actor', 'at', 'detail',
}
FORBIDDEN_COLUMNS = {
    'name', 'full_name', 'email', 'phone', 'mobile', 'contact_number',
    'address', 'customer', 'person', 'respondent', 'password', 'token',
    'secret', 'notes', 'message', 'title', 'description', 'free_text',
    'price', 'cost', 'currency', 'licence', 'license', 'gps', 'provider',
    'url',
}


class MutableClock:
    def __init__(self, now):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def base_kwargs(**overrides):
    kwargs = {
        'role_label': 'synthetic shift supervisor',
        'tier': 1,
        'channel_label': 'synthetic-radio',
        'acknowledgement_timeout_minutes': 15,
        'actor': ACTOR,
        'at': None,
        'contact_id': None,
    }
    kwargs.update(overrides)
    return kwargs


class ContactBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'contacts.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = ec.PilotEscalationContactRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_contact(
            tenant, **base_kwargs(**overrides))


class ContactCreationTests(ContactBase):
    def test_create_fields_events_defaults_conflicts_constants(self):
        contact = self.create()
        self.assertEqual(set(contact), CONTACT_KEYS)
        self.assertEqual(contact, {
            'contact_id': 'esc_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'role_label': 'synthetic shift supervisor',
            'tier': 1,
            'channel_label': 'synthetic-radio',
            'acknowledgement_timeout_minutes': 15,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'synthetic_only': True,
            'real_person_claimed': False,
            'contact_details_collected': False,
            'message_sent': False,
            'notification_sent': False,
            'external_calls': 0,
        })
        cid = contact['contact_id']
        self.assertEqual(self.registry.get_contact(TENANT_A, cid), contact)
        self.assertIsNone(self.registry.get_contact(TENANT_B, cid))
        self.assertEqual(self.registry.list_contacts(TENANT_A),
                         {'items': [contact], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['contact_id'], cid)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'role_label': 'synthetic shift supervisor',
            'tier': 1,
            'channel_label': 'synthetic-radio',
            'acknowledgement_timeout_minutes': 15,
            'record_source': 'caller_supplied_synthetic',
        })
        second = self.create(
            role_label='  Synthetic   Duty Manager  ', tier=5,
            channel_label='  Synthetic   SMS  ',
            acknowledgement_timeout_minutes=10080,
            contact_id='esc_' + 'a' * 24, at='2026-12-22T12:00:00Z')
        self.assertEqual(second['role_label'], 'Synthetic   Duty Manager')
        self.assertEqual(second['channel_label'], 'Synthetic   SMS')
        self.assertEqual(second['tier'], 5)
        self.assertEqual(second['acknowledgement_timeout_minutes'], 10080)
        # Duplicate explicit contact id rejected without mutation.
        before = self.registry.list_contacts(TENANT_A)
        with self.assertRaises(ec.EscalationContactConflictError) as caught:
            self.create(contact_id=second['contact_id'],
                        role_label='duplicate probe')
        self.assertEqual(str(caught.exception),
                         'Escalation contact already exists')
        self.assertEqual(self.registry.list_contacts(TENANT_A), before)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        # Extra fields rejected.
        with self.assertRaises(ec.EscalationContactValidationError) as caught:
            self.create(role_label='extra probe', email=PII_EMAIL)
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        # Same role/channel/tier allowed with a new id; each has one event.
        duplicate_labels = self.create(
            role_label='synthetic shift supervisor', tier=1,
            channel_label='synthetic-radio',
            acknowledgement_timeout_minutes=15)
        self.assertNotEqual(duplicate_labels['contact_id'], cid)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        # Constants and aliases.
        self.assertEqual(ec.CONTACTS_TABLE, 'pilot_escalation_contacts')
        self.assertEqual(ec.EVENTS_TABLE, 'pilot_escalation_contact_events')
        self.assertEqual(ec.CONTACT_ID_PREFIX, 'esc_')
        self.assertEqual(ec.CONTACT_ID_PATTERN, r'^esc_[0-9a-f]{24}$')
        self.assertEqual(ec.MIN_TIER, 1)
        self.assertEqual(ec.MAX_TIER, 5)
        self.assertEqual(ec.MIN_ACKNOWLEDGEMENT_TIMEOUT_MINUTES, 1)
        self.assertEqual(ec.MAX_ACKNOWLEDGEMENT_TIMEOUT_MINUTES, 10080)
        self.assertEqual(ec.EVENT_ACTIONS, ('created',))
        self.assertEqual(ec.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(ec.DEFAULT_MAX_CONTACTS_PER_TENANT, 5000)
        self.assertEqual(ec.HARD_MAX_CONTACTS_PER_TENANT, 20000)
        self.assertEqual(ec.REDACTED, '[REDACTED]')
        self.assertIn('no real people', ec.LABEL_ONLY_NOTICE.lower())
        self.assertIn('NOT YET READY FOR PILOTS', ec.__doc__)
        self.assertIs(ec.EscalationContactRegistry,
                      ec.PilotEscalationContactRegistry)
        self.assertIs(ec.PilotEscalationContactStore,
                      ec.PilotEscalationContactRegistry)
        self.assertIs(ec.EscalationContactStore,
                      ec.PilotEscalationContactRegistry)
        self.assertIs(ec.PilotEscalationContactRegistry.list_history,
                      ec.PilotEscalationContactRegistry.list_events)
        self.assertIs(ec.PilotEscalationContactRegistry.list_audit,
                      ec.PilotEscalationContactRegistry.list_events)
        self.assertIs(ec.PilotEscalationContactRegistry.chain,
                      ec.PilotEscalationContactRegistry.escalation_chain)
        for name in (
                'PilotEscalationContactRegistry', 'EscalationContactRegistry',
                'PilotEscalationContactStore', 'EscalationContactStore',
                'EscalationContactError', 'EscalationContactValidationError',
                'EscalationContactSecretError', 'EscalationContactPIIError',
                'EscalationContactNotFoundError',
                'EscalationContactConflictError',
                'EscalationContactLimitError',
                'EscalationContactStorageError', 'LABEL_ONLY_NOTICE'):
            self.assertIn(name, ec.__all__)


class ContactValidationTests(ContactBase):
    def test_labels_actor_tiers_timeouts_clock_ids_bounds_no_mutation(self):
        created = self.create()
        before = self.registry.list_contacts(TENANT_A)
        for field in ('role_label', 'channel_label'):
            for bad in (None, '', '   ', 123, 'bad\nlabel', 'x' * 161,
                        '\ud800'):
                with self.subTest(field=field, bad=bad):
                    with self.assertRaises(
                            ec.EscalationContactValidationError) as caught:
                        kwargs = base_kwargs(**{field: bad})
                        self.registry.create_contact(TENANT_A, **kwargs)
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (SECRET_LABEL, PII_EMAIL, PII_PHONE,
                    'https://example.invalid/contact', 'token=abc123456'):
            for field in ('role_label', 'channel_label'):
                with self.subTest(field=field, bad=bad):
                    with self.assertRaises(
                            ec.EscalationContactValidationError) as caught:
                        self.create(**{field: bad})
                    self.assertNotIn(bad, str(caught.exception))
        for bad in (0, 6, -1, 1.0, '1', True, False, None,
                    SECRET_SENTINEL, [1], {'tier': 1}):
            with self.subTest(tier=bad):
                with self.assertRaises(
                        ec.EscalationContactValidationError) as caught:
                    self.create(tier=bad)
                self.assertEqual(str(caught.exception),
                                 'tier must be an integer from 1 to 5')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (0, 10081, -1, 1.0, '15', True, False, None,
                    SECRET_SENTINEL, [15], {'timeout': 15}):
            with self.subTest(timeout=bad):
                with self.assertRaises(
                        ec.EscalationContactValidationError) as caught:
                    self.create(acknowledgement_timeout_minutes=bad)
                self.assertEqual(
                    str(caught.exception),
                    'acknowledgement_timeout_minutes must be an integer '
                    'from 1 to 10080')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Actor PII/secret is redacted in record and event, never echoed.
        redacted = self.create(role_label='redacted actor role', actor=PII_EMAIL)
        self.assertEqual(redacted['created_by'], '[REDACTED]')
        event = self.registry.list_events(
            TENANT_A, contact_id=redacted['contact_id'])['items'][0]
        self.assertEqual(event['actor'], '[REDACTED]')
        self.assertNotIn(PII_EMAIL, json.dumps(event))
        self.assertEqual(self.create(
            role_label='default actor role', actor=None)['created_by'], 'system')
        # Invalid at values and ids.
        for bad in (datetime(2026, 12, 22, 12, 0, 0), 'not-a-time',
                    float('nan'), float('inf'), True, object()):
            with self.assertRaises(ec.EscalationContactValidationError) as caught:
                self.create(role_label='bad clock role', at=bad)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
        for bad in ('', 'esc_bad', 'esc_' + 'g' * 24, 'esc_' + '0' * 23,
                    3, True, SECRET_LABEL):
            with self.assertRaises(ec.EscalationContactValidationError) as caught:
                self.create(contact_id=bad)
            self.assertNotIn(SECRET_LABEL, str(caught.exception))
        # Invalid list/chain query inputs.
        for bad_limit, bad_offset in ((0, 0), (501, 0), (True, 0),
                                      (1, -1), (1, 100001), (1.0, 0),
                                      ('1', 0), (1, True)):
            with self.assertRaises(ec.EscalationContactValidationError):
                self.registry.list_contacts(
                    TENANT_A, limit=bad_limit, offset=bad_offset)
            with self.assertRaises(ec.EscalationContactValidationError):
                self.registry.escalation_chain(
                    TENANT_A, limit=bad_limit, offset=bad_offset)
        with self.assertRaises(ec.EscalationContactValidationError):
            self.registry.list_contacts(TENANT_A, tier=0)
        with self.assertRaises(ec.EscalationContactValidationError):
            self.registry.escalation_chain(TENANT_A, min_tier=4, max_tier=2)
        with self.assertRaises(ec.EscalationContactValidationError):
            self.registry.list_events(TENANT_A, action='deleted')
        # Existing state preserved; failed attempts did not write.
        self.assertEqual(self.registry.get_contact(
            TENANT_A, created['contact_id']), created)
        self.assertEqual(self.registry.list_contacts(TENANT_A)['count'],
                         before['count'] + 2)  # +redacted +default actor

    def test_cap_id_generator_paths_memory_and_closed_failures(self):
        for kwargs in (
                {'max_contacts_per_tenant': 0},
                {'max_contacts_per_tenant': 20001},
                {'now': 3}, {'id_generator': 3}):
            with self.assertRaises(ec.EscalationContactValidationError):
                ec.PilotEscalationContactRegistry(self.path, **kwargs)
        with self.assertRaises(ec.EscalationContactValidationError):
            ec.PilotEscalationContactRegistry(123)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ec.EscalationContactStorageError):
                ec.PilotEscalationContactRegistry(root)
            symlink = root / 'contact-link.sqlite3'
            symlink.symlink_to(root / 'target.sqlite3')
            with self.assertRaises(ec.EscalationContactStorageError):
                ec.PilotEscalationContactRegistry(symlink)
            with self.assertRaises(ec.EscalationContactStorageError):
                ec.PilotEscalationContactRegistry('')
        for bad_gen in (
                lambda prefix: 'bad',
                lambda prefix: 'esc_' + 'g' * 24,
                lambda prefix: 123,
                lambda prefix: (_ for _ in ()).throw(
                    RuntimeError(SECRET_SENTINEL))):
            registry = ec.PilotEscalationContactRegistry(
                ':memory:', now=lambda: BASE.timestamp(),
                id_generator=bad_gen)
            try:
                with self.assertRaises(ec.EscalationContactError) as caught:
                    registry.create_contact(TENANT_A, **base_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'Escalation contact id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        with ec.PilotEscalationContactRegistry(
                ':memory:', now=lambda: BASE.timestamp()) as memory:
            found = memory.create_contact(TENANT_A, **base_kwargs())
            self.assertTrue(found['contact_id'].startswith('esc_'))
            memory.close()
            memory.close()
            for action in (
                    lambda: memory.get_contact(TENANT_A, found['contact_id']),
                    lambda: memory.list_contacts(TENANT_A),
                    lambda: memory.escalation_chain(TENANT_A),
                    lambda: memory.list_events(TENANT_A),
                    lambda: memory.create_contact(TENANT_A, **base_kwargs())):
                with self.assertRaises(ec.EscalationContactStorageError):
                    action()
        capped = ec.PilotEscalationContactRegistry(
            self.root / 'capped.sqlite3', now=self.clock,
            max_contacts_per_tenant=1)
        try:
            first = capped.create_contact(TENANT_A, **base_kwargs())
            with self.assertRaises(ec.EscalationContactLimitError) as caught:
                capped.create_contact(TENANT_A, **base_kwargs(
                    role_label='second role'))
            self.assertEqual(str(caught.exception),
                             'Escalation contact limit reached for this tenant')
            self.assertEqual(capped.list_contacts(TENANT_A)['count'], 1)
            self.assertEqual(capped.get_contact(TENANT_A, first['contact_id']),
                             first)
            # Another tenant has independent cap and id namespace.
            other = capped.create_contact(TENANT_B, **base_kwargs())
            self.assertEqual(other['tenant_id'], TENANT_B)
        finally:
            capped.close()


class ContactQueryIsolationTests(ContactBase):
    def test_list_filters_chain_ordering_pagination_and_events(self):
        c1 = self.create(
            role_label='Role Alpha', tier=1, channel_label='radio',
            acknowledgement_timeout_minutes=30,
            contact_id='esc_' + '0' * 23 + '1')
        self.advance(1)
        c2 = self.create(
            role_label='Role Bravo', tier=1, channel_label='sms',
            acknowledgement_timeout_minutes=10,
            contact_id='esc_' + '0' * 23 + '2')
        self.advance(1)
        c3 = self.create(
            role_label='Role Charlie', tier=2, channel_label='radio',
            acknowledgement_timeout_minutes=5,
            contact_id='esc_' + '0' * 23 + '3')
        self.advance(1)
        c4 = self.create(
            role_label='Role Delta', tier=5, channel_label='email',
            acknowledgement_timeout_minutes=60,
            contact_id='esc_' + '0' * 23 + '4')
        # List newest-created first then contact_id ascending.
        listed = self.registry.list_contacts(TENANT_A)
        self.assertEqual([item['contact_id'] for item in listed['items']],
                         [c4['contact_id'], c3['contact_id'],
                          c2['contact_id'], c1['contact_id']])
        self.assertEqual(self.registry.list_contacts(
            TENANT_A, tier=1)['count'], 2)
        self.assertEqual(self.registry.list_contacts(
            TENANT_A, channel_label='  RADIO ')['count'], 2)
        self.assertEqual(self.registry.list_contacts(
            TENANT_A, role_label='  role   ALPHA ')['items'][0]['contact_id'],
            c1['contact_id'])
        self.assertEqual(self.registry.list_contacts(
            TENANT_A, tier=2, channel_label='radio')['items'][0]['contact_id'],
            c3['contact_id'])
        self.assertEqual(self.registry.list_contacts(
            TENANT_A, limit=2, offset=1)['items'][1]['contact_id'],
            c2['contact_id'])
        # Deterministic chain: tier ASC, timeout ASC, contact_id ASC.
        chain = self.registry.escalation_chain(TENANT_A)
        self.assertEqual(chain['tenant_id'], TENANT_A)
        self.assertEqual(chain['count'], 4)
        self.assertEqual(chain['ordered_by'], [
            'tier ASC', 'acknowledgement_timeout_minutes ASC',
            'contact_id ASC'])
        self.assertTrue(chain['synthetic_only'])
        self.assertEqual(chain['external_calls'], 0)
        self.assertEqual([item['contact_id'] for item in chain['items']],
                         [c2['contact_id'], c1['contact_id'],
                          c3['contact_id'], c4['contact_id']])
        self.assertEqual(self.registry.chain(TENANT_A), chain)
        radio = self.registry.escalation_chain(TENANT_A, channel_label='radio')
        self.assertEqual([item['contact_id'] for item in radio['items']],
                         [c1['contact_id'], c3['contact_id']])
        tiers = self.registry.escalation_chain(TENANT_A, min_tier=2, max_tier=5)
        self.assertEqual([item['contact_id'] for item in tiers['items']],
                         [c3['contact_id'], c4['contact_id']])
        self.assertEqual([item['contact_id'] for item in
                          self.registry.escalation_chain(
                              TENANT_A, limit=2, offset=1)['items']],
                         [c1['contact_id'], c3['contact_id']])
        self.assertEqual(self.registry.escalation_chain(
            TENANT_A, channel_label='sms', min_tier=1, max_tier=1)['count'], 1)
        # Events chronological with filters/pagination; no send/secret fields.
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 4)
        self.assertEqual([e['action'] for e in events['items']],
                         ['created'] * 4)
        self.assertEqual(self.registry.list_events(
            TENANT_A, contact_id=c3['contact_id'])['count'], 1)
        self.assertEqual(self.registry.list_events(
            TENANT_A, limit=2, offset=2)['items'][0]['contact_id'],
            c3['contact_id'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='created')['count'], 4)
        blob = json.dumps(events)
        for forbidden in (PII_EMAIL, PII_PHONE, SECRET_SENTINEL,
                          'message_sent": true', 'notification_sent": true'):
            self.assertNotIn(forbidden, blob)

    def test_strict_tenant_isolation_same_ids_labels_and_events(self):
        shared_id = 'esc_' + '1' * 24
        a = self.create(TENANT_A, role_label='Shared Role', tier=3,
                        channel_label='shared-channel',
                        acknowledgement_timeout_minutes=20,
                        contact_id=shared_id)
        b = self.create(TENANT_B, role_label='Shared Role', tier=1,
                        channel_label='shared-channel',
                        acknowledgement_timeout_minutes=5,
                        contact_id=shared_id, actor='bravo-actor')
        self.create(TENANT_A, role_label='Another Role', tier=4,
                    channel_label='radio',
                    acknowledgement_timeout_minutes=40,
                    contact_id='esc_' + '2' * 24)
        self.assertEqual(self.registry.list_contacts(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_contacts(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.get_contact(TENANT_A, shared_id),
                         a)
        self.assertEqual(self.registry.get_contact(TENANT_B, shared_id),
                         b)
        self.assertEqual([item['contact_id'] for item in
                          self.registry.escalation_chain(TENANT_A)['items']],
                         [shared_id, 'esc_' + '2' * 24])
        self.assertEqual([item['contact_id'] for item in
                          self.registry.escalation_chain(TENANT_B)['items']],
                         [shared_id])
        self.assertNotIn('bravo-actor',
                         json.dumps(self.registry.list_events(TENANT_A)))
        self.assertNotIn('Another Role',
                         json.dumps(self.registry.list_contacts(TENANT_B)))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        missing = 'ten_missing_a464'
        self.assertIsNone(self.registry.get_contact(missing, shared_id))
        self.assertEqual(self.registry.list_contacts(missing)['count'], 0)
        self.assertEqual(self.registry.escalation_chain(missing)['count'], 0)
        self.assertEqual(self.registry.list_events(missing)['count'], 0)
        for bad_tenant in (None, '', ' ', 'bad tenant', 'bad\nid',
                           'x' * 201, 3, True):
            with self.assertRaises(ec.EscalationContactValidationError) as caught:
                self.registry.list_contacts(bad_tenant)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))


class ContactPersistenceGuardTests(ContactBase):
    def test_private_persistence_schema_triggers_memory_and_ast(self):
        created = self.create()
        self.advance(10)
        second = self.create(role_label='Second role', tier=2,
                             channel_label='sms',
                             acknowledgement_timeout_minutes=25)
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), '0o600')
        self.assertEqual(oct(self.path.parent.stat().st_mode & 0o777), '0o700')
        with sqlite3.connect(str(self.path)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],
                             'ok')
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({ec.CONTACTS_TABLE, ec.EVENTS_TABLE} <= tables)
            contact_cols = {row[1] for row in db.execute(
                'PRAGMA table_info(' + ec.CONTACTS_TABLE + ')')}
            event_cols = {row[1] for row in db.execute(
                'PRAGMA table_info(' + ec.EVENTS_TABLE + ')')}
            self.assertEqual(contact_cols, CONTACT_COLUMNS)
            self.assertEqual(event_cols, EVENT_COLUMNS)
            for cols in (contact_cols, event_cols):
                self.assertFalse(cols & FORBIDDEN_COLUMNS)
            triggers = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({
                'trg_pilot_escalation_contacts_no_update',
                'trg_pilot_escalation_contacts_no_delete',
                'trg_pilot_escalation_contact_events_no_update',
                'trg_pilot_escalation_contact_events_no_delete'} <= triggers)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ec.CONTACTS_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + ec.CONTACTS_TABLE
                           + " SET role_label='tamper'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + ec.CONTACTS_TABLE + ' SET tier=5')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ec.EVENTS_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + ec.EVENTS_TABLE + " SET actor='tamper'")
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + ec.CONTACTS_TABLE).fetchone()[0], 2)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + ec.EVENTS_TABLE).fetchone()[0], 2)
        reopened = ec.PilotEscalationContactRegistry(
            self.path, now=lambda: (BASE + timedelta(minutes=5)).timestamp())
        try:
            self.assertEqual(
                reopened.get_contact(TENANT_A, created['contact_id']), created)
            self.assertEqual(reopened.get_contact(
                TENANT_A, second['contact_id']), second)
            chain = reopened.escalation_chain(TENANT_A)
            self.assertEqual([item['tier'] for item in chain['items']], [1, 2])
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
            self.advance(5)
            third = reopened.create_contact(
                TENANT_A, **base_kwargs(role_label='Reopened saved contact'))
            self.assertEqual(third['created_at'],
                             iso(BASE + timedelta(minutes=5)))
        finally:
            reopened.close()
        source = Path(ec.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth'}
        self.assertTrue(imported <= allowed, imported - allowed)
        self.assertIn('tenant_auth', imported)
        for forbidden in ('socket', 'http', 'urllib', 'requests', 'subprocess',
                          'smtplib', 'openai', 'fastapi', 'deploy'):
            self.assertNotIn(forbidden, imported)


if __name__ == '__main__':
    unittest.main()
