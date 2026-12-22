"""A456 deterministic synthetic tests for pilot release registry backend.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied release labels only. No real releases, deployments,
rollbacks, customers, emails, secrets, network or providers are used. Proves
record validation/redaction, label-only honesty, legal lifecycle, append-only
events, queries/filters/pagination, deterministic rollups, strict tenant
isolation, private persistence/triggers and fixed secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_release_registry as rr

BASE = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a456_alpha'
TENANT_B = 'ten_a456_bravo'
TENANT_C = 'ten_a456_charlie'
ACTOR = 'synthetic-admin-a456'
ACTOR_TWO = 'synthetic-operator-a456'
SECRET_SENTINEL = 'SYNTHETIC-A456-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
PII_LABEL = 'person.a456@example.invalid'
RECORD_KEYS = {
    'release_id', 'tenant_id', 'version_label', 'channel', 'status',
    'is_draft', 'is_approved', 'is_rolled_back', 'notes_label',
    'rollback_target_version_label', 'created_at', 'created_by',
    'updated_at', 'updated_by', 'status_changed_at', 'approved_at',
    'approved_by', 'rolled_back_at', 'rolled_back_by', 'revision',
    'record_source', 'labels_only', 'deployment_performed',
    'deployment_claimed', 'real_release_verified', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'release_id', 'action', 'actor', 'at', 'detail',
}
RECORD_COLUMNS = {
    'tenant_id', 'release_id', 'version_label', 'version_key', 'channel',
    'notes_label', 'notes_key', 'status', 'rollback_target_version_label',
    'rollback_target_version_key', 'created_by', 'created_at', 'updated_by',
    'updated_at', 'status_changed_at', 'approved_by', 'approved_at',
    'rolled_back_by', 'rolled_back_at', 'revision',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'release_id', 'action', 'actor', 'at', 'detail',
}
FORBIDDEN_COLUMNS = {
    'email', 'phone', 'contact', 'customer', 'address', 'password', 'token',
    'secret', 'price', 'cost', 'currency', 'licence', 'license', 'gps',
    'provider', 'deployment_url', 'url', 'free_text',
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
        'version_label': '2026.12.22-rc1',
        'channel': 'pilot',
        'notes_label': 'synthetic notes label one',
        'actor': ACTOR,
        'at': None,
        'release_id': None,
    }
    kwargs.update(overrides)
    return kwargs


class ReleaseBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'releases.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = rr.PilotReleaseRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_release(
            tenant, **base_kwargs(**overrides))


class ReleaseCreationTests(ReleaseBase):
    def test_create_fields_events_defaults_conflict_extra_constants(self):
        record = self.create()
        self.assertEqual(set(record), RECORD_KEYS)
        self.assertEqual(record, {
            'release_id': 'rel_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'version_label': '2026.12.22-rc1',
            'channel': 'pilot',
            'status': 'draft',
            'is_draft': True,
            'is_approved': False,
            'is_rolled_back': False,
            'notes_label': 'synthetic notes label one',
            'rollback_target_version_label': None,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'updated_at': iso(BASE),
            'updated_by': ACTOR,
            'status_changed_at': iso(BASE),
            'approved_at': None,
            'approved_by': None,
            'rolled_back_at': None,
            'rolled_back_by': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'deployment_performed': False,
            'deployment_claimed': False,
            'real_release_verified': False,
            'external_calls': 0,
        })
        gid = record['release_id']
        self.assertEqual(self.registry.get_release(TENANT_A, gid), record)
        self.assertIsNone(self.registry.get_release(TENANT_B, gid))
        listed = self.registry.list_releases(TENANT_A)
        self.assertEqual(listed, {'items': [record], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['release_id'], gid)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'version_label': '2026.12.22-rc1',
            'channel': 'pilot',
            'notes_label': 'synthetic notes label one',
            'status': 'draft',
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
        })
        self.assertEqual(self.registry.rollups(TENANT_A), {
            'tenant_id': TENANT_A,
            'total': 1,
            'by_status': {'draft': 1, 'approved': 0, 'rolled_back': 0},
            'by_channel': {'internal': 0, 'pilot': 1, 'production': 0},
            'by_channel_status': {
                'internal': {'draft': 0, 'approved': 0, 'rolled_back': 0},
                'pilot': {'draft': 1, 'approved': 0, 'rolled_back': 0},
                'production': {'draft': 0, 'approved': 0, 'rolled_back': 0},
            },
            'rolled_back_with_target': 0,
        })
        # Explicit id, trimmed labels, deterministic clock timestamp.
        second = self.create(
            version_label='  Release   Beta  ', channel='internal',
            notes_label='  Synthetic   Notes  ', release_id='rel_' + 'a' * 24,
            at='2026-12-22T12:00:00Z')
        self.assertEqual(second['version_label'], 'Release   Beta')
        self.assertEqual(second['notes_label'], 'Synthetic   Notes')
        self.assertIsNone(second['approved_at'])
        # Same family/version after trimming/casefold conflicts per channel.
        before_plans = self.registry.list_releases(TENANT_A)
        with self.assertRaises(rr.ReleaseConflictError) as caught:
            self.create(version_label='release beta', channel='internal')
        self.assertEqual(str(caught.exception),
                         'Release version already exists for this channel')
        with self.assertRaises(rr.ReleaseConflictError) as caught:
            self.create(release_id=second['release_id'],
                        version_label='different-version')
        self.assertEqual(str(caught.exception), 'Release record already exists')
        self.assertEqual(self.registry.list_releases(TENANT_A), before_plans)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        # Same version label on another channel is allowed.
        other_channel = self.create(
            version_label='release beta', channel='pilot',
            release_id='rel_' + 'b' * 24)
        self.assertEqual(other_channel['channel'], 'pilot')
        # Extra fields rejected and no mutation.
        before = self.registry.list_releases(TENANT_A)
        with self.assertRaises(rr.ReleaseValidationError) as caught:
            self.create(version_label='extra-probe', deployment_url='x')
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_releases(TENANT_A), before)
        # Constants/aliases.
        self.assertEqual(rr.RECORDS_TABLE, 'pilot_release_registry')
        self.assertEqual(rr.EVENTS_TABLE, 'pilot_release_events')
        self.assertEqual(rr.RELEASE_ID_PREFIX, 'rel_')
        self.assertEqual(rr.RELEASE_ID_PATTERN, r'^rel_[0-9a-f]{24}$')
        self.assertEqual(rr.CHANNELS, ('internal', 'pilot', 'production'))
        self.assertEqual(rr.STATUSES, ('draft', 'approved', 'rolled_back'))
        self.assertEqual(rr.LEGAL_TRANSITIONS, {
            'draft': ('approved',), 'approved': ('rolled_back',),
            'rolled_back': ()})
        self.assertEqual(rr.EVENT_ACTIONS,
                         ('created', 'approved', 'rolled_back'))
        self.assertEqual(rr.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(rr.DEFAULT_MAX_RELEASES_PER_TENANT, 5000)
        self.assertEqual(rr.HARD_MAX_RELEASES_PER_TENANT, 20000)
        self.assertEqual(rr.REDACTED, '[REDACTED]')
        self.assertIn('not a real deployment', rr.LABEL_ONLY_NOTICE)
        self.assertIn('deployment', rr.LABEL_ONLY_NOTICE.lower())
        self.assertIn('NOT YET READY FOR PILOTS', rr.__doc__)
        self.assertIs(rr.ReleaseRegistry, rr.PilotReleaseRegistry)
        self.assertIs(rr.PilotReleaseStore, rr.PilotReleaseRegistry)
        self.assertIs(rr.ReleaseStore, rr.PilotReleaseRegistry)
        self.assertIs(rr.PilotReleaseRegistry.list_history,
                      rr.PilotReleaseRegistry.list_events)
        self.assertIs(rr.PilotReleaseRegistry.list_audit,
                      rr.PilotReleaseRegistry.list_events)
        for name in (
                'PilotReleaseRegistry', 'ReleaseRegistry', 'PilotReleaseStore',
                'ReleaseStore', 'ReleaseRegistryError',
                'ReleaseValidationError', 'ReleaseSecretError',
                'ReleasePIIError', 'ReleaseNotFoundError',
                'ReleaseConflictError', 'ReleaseStateError',
                'ReleaseLimitError', 'ReleaseStorageError', 'LABEL_ONLY_NOTICE'):
            self.assertIn(name, rr.__all__)


class ReleaseValidationTests(ReleaseBase):
    def test_labels_channels_actor_clock_ids_bounds_no_mutation(self):
        created = self.create()
        before_records = self.registry.list_releases(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        for field in ('version_label', 'notes_label'):
            for bad in (None, '', '   ', 123, 'bad\nlabel', 'x' * 161,
                        '\ud800'):
                with self.subTest(field=field, bad=bad):
                    with self.assertRaises(rr.ReleaseValidationError) as caught:
                        self.create(**{field: bad, 'version_label':
                                       'valid-probe' if field != 'version_label'
                                       else bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('sk-SYNTHETICSECRET7a4c', PII_LABEL,
                    'https://example.invalid/release',
                    'token=abc123456'):
            with self.assertRaises(rr.ReleaseValidationError) as caught:
                self.create(version_label=bad)
            self.assertNotIn(bad, str(caught.exception))
        for bad in (PII_LABEL, '+61 400 000 000', 'secret=abc123456',
                    'https://example.invalid/note', 'bad\x00note'):
            with self.assertRaises(rr.ReleaseValidationError) as caught:
                self.create(version_label='unique-valid-note',
                            notes_label=bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('prod', 'Production', 'staging', '', None, 3, 'PILOT'):
            with self.subTest(channel=bad):
                with self.assertRaises(rr.ReleaseValidationError) as caught:
                    self.create(version_label='valid-channel-probe',
                                channel=bad)
                self.assertEqual(
                    str(caught.exception),
                    'channel must be one of: internal, pilot, production')
        # Actor containing PII/secret is stored redacted, never echoed.
        redacted = self.create(
            version_label='redacted-actor', actor=PII_LABEL)
        self.assertEqual(redacted['created_by'], '[REDACTED]')
        self.assertEqual(redacted['updated_by'], '[REDACTED]')
        event = [item for item in self.registry.list_events(TENANT_A)['items']
                 if item['release_id'] == redacted['release_id']][0]
        self.assertEqual(event['actor'], '[REDACTED]')
        self.assertNotIn(PII_LABEL, json.dumps(event))
        self.assertEqual(self.create(
            version_label='default-actor', actor=None)['created_by'], 'system')
        # Bad ids.
        for bad in ('', 'rel_bad', 'rel_' + 'g' * 24, 'rel_' + '0' * 23,
                    3, True, SECRET_LABEL):
            with self.assertRaises(rr.ReleaseValidationError) as caught:
                self.create(version_label='bad-id-probe', release_id=bad)
            self.assertNotIn(SECRET_LABEL, str(caught.exception))
        # Bad clocks.
        for bad in (datetime(2026, 12, 22, 12, 0, 0),
                    'not-a-time', float('nan'), float('inf'), True, object()):
            with self.assertRaises(rr.ReleaseValidationError) as caught:
                self.create(version_label='bad-clock-probe', at=bad)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
        for bad_limit, bad_offset in ((0, 0), (501, 0), (True, 0),
                                      (1, -1), (1, 100001), (1.0, 0),
                                      ('1', 0), (1, True)):
            with self.assertRaises(rr.ReleaseValidationError):
                self.registry.list_releases(
                    TENANT_A, limit=bad_limit, offset=bad_offset)
        for bad in (None, 'unknown', 1):
            if bad is None:
                continue
            with self.assertRaises(rr.ReleaseValidationError):
                self.registry.list_releases(TENANT_A, status=bad)
            with self.assertRaises(rr.ReleaseValidationError):
                self.registry.list_releases(TENANT_A, channel=bad)
        with self.assertRaises(rr.ReleaseValidationError):
            self.registry.list_events(TENANT_A, action='deleted')
        with self.assertRaises(rr.ReleaseValidationError) as caught:
            self.registry.create_release(
                TENANT_A, version_label='extra-probe', channel='pilot',
                notes_label='note', deployment_performed=True)
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        # No failed call mutated existing rows/events beyond redacted/default
        # creates above; verify original created row unchanged.
        self.assertEqual(self.registry.get_release(
            TENANT_A, created['release_id']), created)
        self.assertGreaterEqual(
            self.registry.list_events(TENANT_A)['count'],
            before_events['count'])
        self.assertGreaterEqual(
            self.registry.list_releases(TENANT_A)['count'],
            before_records['count'])

    def test_cap_id_generator_paths_and_closed_store_failures(self):
        with self.assertRaises(rr.ReleaseValidationError):
            rr.PilotReleaseRegistry(self.path, now=self.clock,
                                    max_releases_per_tenant=0)
        with self.assertRaises(rr.ReleaseValidationError):
            rr.PilotReleaseRegistry(self.path, now=self.clock,
                                    max_releases_per_tenant=20001)
        with self.assertRaises(rr.ReleaseValidationError):
            rr.PilotReleaseRegistry(self.path, now=3)
        with self.assertRaises(rr.ReleaseValidationError):
            rr.PilotReleaseRegistry(self.path, id_generator=3)
        with self.assertRaises(rr.ReleaseValidationError):
            rr.PilotReleaseRegistry(123)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(rr.ReleaseStorageError):
                rr.PilotReleaseRegistry(root)
            symlink = root / 'release-link.sqlite3'
            symlink.symlink_to(root / 'target.sqlite3')
            with self.assertRaises(rr.ReleaseStorageError):
                rr.PilotReleaseRegistry(symlink, now=lambda: BASE.timestamp())
            with self.assertRaises(rr.ReleaseStorageError):
                rr.PilotReleaseRegistry('', now=lambda: BASE.timestamp())

        for bad_generator in (
                lambda prefix: 'bad',
                lambda prefix: 'rel_' + 'g' * 24,
                lambda prefix: 123,
                lambda prefix: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL))):
            registry = rr.PilotReleaseRegistry(
                ':memory:', now=lambda: BASE.timestamp(),
                id_generator=bad_generator)
            try:
                with self.assertRaises(rr.ReleaseRegistryError) as caught:
                    registry.create_release(TENANT_A, **base_kwargs())
                self.assertEqual(str(caught.exception),
                                 'Release id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()

        with rr.PilotReleaseRegistry(
                ':memory:', now=lambda: BASE.timestamp()) as memory:
            record = memory.create_release(TENANT_A, **base_kwargs())
            self.assertTrue(record['release_id'].startswith('rel_'))
            memory.close()
            memory.close()  # idempotent
            for action in (
                    lambda: memory.get_release(TENANT_A, record['release_id']),
                    lambda: memory.list_releases(TENANT_A),
                    lambda: memory.rollups(TENANT_A),
                    lambda: memory.list_events(TENANT_A),
                    lambda: memory.create_release(TENANT_A, **base_kwargs())):
                with self.assertRaises(rr.ReleaseStorageError):
                    action()

        capped = rr.PilotReleaseRegistry(
            self.root / 'capped.sqlite3', now=self.clock,
            max_releases_per_tenant=1)
        try:
            first = capped.create_release(TENANT_A, **base_kwargs())
            with self.assertRaises(rr.ReleaseLimitError) as caught:
                capped.create_release(TENANT_A, **base_kwargs(
                    version_label='second'))
            self.assertEqual(str(caught.exception),
                             'Release record limit reached for this tenant')
            self.assertEqual(len(capped.list_releases(TENANT_A)['items']), 1)
            self.assertEqual(capped.get_release(TENANT_A, first['release_id']),
                             first)
            self.assertEqual(capped.list_events(TENANT_A)['count'], 1)
            # Another tenant has its own quota and independent ids.
            other = capped.create_release(TENANT_B, **base_kwargs())
            self.assertEqual(other['tenant_id'], TENANT_B)
        finally:
            capped.close()


class ReleaseLifecycleTests(ReleaseBase):
    def test_lifecycle_events_rollback_target_clock_and_errors(self):
        record = self.create()
        rid = record['release_id']
        self.advance(10)
        approved = self.registry.approve_release(
            TENANT_A, rid, actor=ACTOR_TWO, at=self.clock.now)
        self.assertEqual(approved['status'], 'approved')
        self.assertTrue(approved['is_approved'])
        self.assertFalse(approved['is_draft'])
        self.assertFalse(approved['is_rolled_back'])
        self.assertEqual(approved['revision'], 2)
        self.assertEqual(approved['created_at'], iso(BASE))
        self.assertEqual(approved['approved_at'], iso(self.clock.now))
        self.assertEqual(approved['approved_by'], ACTOR_TWO)
        self.assertEqual(approved['updated_at'], iso(self.clock.now))
        self.assertEqual(approved['status_changed_at'], iso(self.clock.now))
        self.assertEqual(approved['rollback_target_version_label'], None)
        # Same/illegal transitions fail without mutation.
        before = self.registry.get_release(TENANT_A, rid)
        with self.assertRaises(rr.ReleaseStateError) as caught:
            self.registry.approve_release(TENANT_A, rid)
        self.assertEqual(str(caught.exception),
                         'Invalid release status transition')
        self.assertEqual(self.registry.get_release(TENANT_A, rid), before)
        # Backwards clock rejected.
        with self.assertRaises(rr.ReleaseStateError) as caught:
            self.registry.rollback_release(
                TENANT_A, rid, rollback_target_version_label='2026.12.01',
                at=BASE)
        self.assertEqual(str(caught.exception),
                         'Release update time cannot precede the previous update')
        # Rollback requires a valid target version label.
        for bad in (None, '', '   ', 'person@example.invalid',
                    'secret=abc123456', 'https://example.invalid/target',
                    'x' * 161, 3):
            with self.assertRaises(rr.ReleaseValidationError) as caught:
                self.registry.rollback_release(
                    TENANT_A, rid, rollback_target_version_label=bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.get_release(TENANT_A, rid), approved)
        self.advance(10)
        rolled = self.registry.rollback_release(
            TENANT_A, rid, rollback_target_version_label='  2026.12.01  ',
            actor=ACTOR_TWO)
        self.assertEqual(rolled['status'], 'rolled_back')
        self.assertTrue(rolled['is_rolled_back'])
        self.assertEqual(rolled['rollback_target_version_label'], '2026.12.01')
        self.assertEqual(rolled['revision'], 3)
        self.assertEqual(rolled['approved_at'], approved['approved_at'])
        self.assertEqual(rolled['approved_by'], approved['approved_by'])
        self.assertEqual(rolled['rolled_back_at'], iso(self.clock.now))
        self.assertEqual(rolled['rolled_back_by'], ACTOR_TWO)
        self.assertEqual(rolled['updated_at'], iso(self.clock.now))
        # rolled_back is terminal; no more transitions.
        for action in (
                lambda: self.registry.approve_release(TENANT_A, rid),
                lambda: self.registry.rollback_release(
                    TENANT_A, rid,
                    rollback_target_version_label='2026.12.01')):
            with self.assertRaises(rr.ReleaseStateError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Invalid release status transition')
        self.assertEqual(self.registry.get_release(TENANT_A, rid), rolled)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 3)
        self.assertEqual([item['action'] for item in events['items']],
                         ['created', 'approved', 'rolled_back'])
        self.assertEqual(events['items'][1]['detail'], {
            'from_status': 'draft', 'to_status': 'approved', 'revision': 2})
        self.assertEqual(events['items'][2]['detail'], {
            'from_status': 'approved', 'to_status': 'rolled_back',
            'rollback_target_version_label': '2026.12.01', 'revision': 3})
        self.assertEqual(events['items'][2]['actor'], ACTOR_TWO)
        # Filters and pagination on events.
        self.assertEqual(self.registry.list_events(
            TENANT_A, release_id=rid, action='approved')['count'], 1)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='rolled_back')['items'][0]['release_id'], rid)
        self.assertEqual(self.registry.list_events(
            TENANT_A, limit=1, offset=1)['items'][0]['action'], 'approved')
        # Missing/foreign targets raise same generic not-found.
        missing = 'rel_' + 'f' * 24
        for action in (
                lambda: self.registry.approve_release(TENANT_A, missing),
                lambda: self.registry.rollback_release(
                    TENANT_A, missing,
                    rollback_target_version_label='target')):
            with self.assertRaises(rr.ReleaseNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Release record not found')
        self.assertIsNone(self.registry.get_release(TENANT_A, missing))
        # Unicode labels normalized in filters/upserts but display trimmed.
        unicode_rec = self.create(
            version_label='  Café   Release  1  ', channel='internal',
            notes_label='  Nöte   label  ', release_id='rel_' + 'c' * 24)
        self.assertEqual(unicode_rec['version_label'], 'Café   Release  1')
        self.assertEqual(self.registry.list_releases(
            TENANT_A, version_label='  CAFÉ   RELEASE  1  ')['count'], 1)


class ReleaseQueryRollupIsolationTests(ReleaseBase):
    def test_list_filters_rollups_wrappers_validation(self):
        r1 = self.create(
            version_label='alpha', channel='internal', notes_label='n1',
            release_id='rel_' + '0' * 23 + '1')
        self.advance(1)
        r2 = self.create(
            version_label='beta', channel='pilot', notes_label='n2',
            release_id='rel_' + '0' * 23 + '2')
        self.advance(1)
        r3 = self.create(
            version_label='gamma', channel='production', notes_label='n3',
            release_id='rel_' + '0' * 23 + '3')
        self.advance(1)
        r4 = self.create(
            version_label='delta', channel='pilot', notes_label='n4',
            release_id='rel_' + '0' * 23 + '4')
        self.advance(1)
        self.registry.approve_release(TENANT_A, r2['release_id'])
        self.registry.approve_release(TENANT_A, r3['release_id'])
        self.registry.rollback_release(
            TENANT_A, r3['release_id'],
            rollback_target_version_label='previous-prod')
        self.advance(1)
        self.registry.approve_release(TENANT_A, r4['release_id'])
        listed = self.registry.list_releases(TENANT_A)
        self.assertEqual(set(listed), {'items', 'count'})
        self.assertEqual(listed['count'], 4)
        self.assertEqual(
            [item['release_id'] for item in listed['items']],
            [r4['release_id'], r3['release_id'], r2['release_id'],
             r1['release_id']])
        self.assertEqual(self.registry.list_releases(
            TENANT_A, status='draft')['count'], 1)
        self.assertEqual(self.registry.list_releases(
            TENANT_A, status='approved')['count'], 2)
        self.assertEqual(self.registry.list_releases(
            TENANT_A, status='rolled_back')['count'], 1)
        self.assertEqual(self.registry.list_releases(
            TENANT_A, channel='pilot')['count'], 2)
        self.assertEqual(self.registry.list_releases(
            TENANT_A, channel='internal')['items'][0]['release_id'],
            r1['release_id'])
        self.assertEqual(self.registry.list_releases(
            TENANT_A, version_label='BETA')['items'][0]['release_id'],
            r2['release_id'])
        self.assertEqual(self.registry.list_releases(
            TENANT_A, status='approved', channel='pilot')['count'], 2)
        self.assertEqual(self.registry.list_releases(
            TENANT_A, limit=2, offset=0)['items'][0]['release_id'],
            r4['release_id'])
        self.assertEqual(self.registry.list_releases(
            TENANT_A, limit=2, offset=2)['items'][1]['release_id'],
            r1['release_id'])
        self.assertEqual(self.registry.list_releases(
            TENANT_A, limit=2, offset=4)['count'], 0)
        rolled = self.registry.rollups(TENANT_A)
        self.assertEqual(rolled['total'], 4)
        self.assertEqual(rolled['by_status'],
                         {'draft': 1, 'approved': 2, 'rolled_back': 1})
        self.assertEqual(rolled['by_channel'],
                         {'internal': 1, 'pilot': 2, 'production': 1})
        self.assertEqual(rolled['by_channel_status']['pilot'],
                         {'draft': 0, 'approved': 2, 'rolled_back': 0})
        self.assertEqual(rolled['rolled_back_with_target'], 1)
        self.assertEqual(self.registry.status_rollup(TENANT_A), {
            'tenant_id': TENANT_A, 'total': 4,
            'by_status': {'draft': 1, 'approved': 2, 'rolled_back': 1},
            'rolled_back_with_target': 1})
        self.assertEqual(self.registry.channel_rollup(TENANT_A), {
            'tenant_id': TENANT_A, 'total': 4,
            'by_channel': {'internal': 1, 'pilot': 2, 'production': 1},
            'by_channel_status': {
                'internal': {'draft': 1, 'approved': 0, 'rolled_back': 0},
                'pilot': {'draft': 0, 'approved': 2, 'rolled_back': 0},
                'production': {'draft': 0, 'approved': 0, 'rolled_back': 1},
            }})
        # filters validation and empty tenant rollup
        self.assertEqual(self.registry.rollups(TENANT_C), {
            'tenant_id': TENANT_C, 'total': 0,
            'by_status': {'draft': 0, 'approved': 0, 'rolled_back': 0},
            'by_channel': {'internal': 0, 'pilot': 0, 'production': 0},
            'by_channel_status': {
                'internal': {'draft': 0, 'approved': 0, 'rolled_back': 0},
                'pilot': {'draft': 0, 'approved': 0, 'rolled_back': 0},
                'production': {'draft': 0, 'approved': 0, 'rolled_back': 0}},
            'rolled_back_with_target': 0})
        with self.assertRaises(rr.ReleaseValidationError) as caught:
            self.registry.list_releases(TENANT_A, status='live')
        self.assertEqual(str(caught.exception),
                         'status must be one of: draft, approved, rolled_back')
        with self.assertRaises(rr.ReleaseValidationError) as caught:
            self.registry.list_releases(TENANT_A, channel='live')
        self.assertEqual(str(caught.exception),
                         'channel must be one of: internal, pilot, production')
        with self.assertRaises(rr.ReleaseValidationError) as caught:
            self.registry.list_releases(TENANT_A, version_label=PII_LABEL)
        self.assertNotIn(PII_LABEL, str(caught.exception))
        with self.assertRaises(rr.ReleaseValidationError):
            self.registry.list_events(TENANT_A, limit=0)
        with self.assertRaises(rr.ReleaseValidationError):
            self.registry.list_events(TENANT_A, limit=501)

    def test_strict_tenant_isolation_same_ids_labels_and_events(self):
        shared_id = 'rel_' + '1' * 24
        shared_version = 'same-version-2026'
        a = self.create(
            TENANT_A, version_label=shared_version, channel='production',
            notes_label='alpha note', release_id=shared_id)
        self.create(
            TENANT_B, version_label=shared_version, channel='production',
            notes_label='bravo note', release_id=shared_id,
            actor='bravo-admin')
        self.create(
            TENANT_A, version_label='other-version', channel='pilot',
            notes_label='alpha second', release_id='rel_' + '2' * 24)
        b_list = self.registry.list_releases(TENANT_B)
        self.assertEqual(b_list['count'], 1)
        self.assertEqual(b_list['items'][0]['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.list_releases(TENANT_A)['count'], 2)
        # Tenant A can approve/rollback only its own id and does not alter B.
        approved = self.registry.approve_release(
            TENANT_A, shared_id, actor=ACTOR, at=BASE + timedelta(seconds=1))
        self.assertEqual(approved['tenant_id'], TENANT_A)
        with self.assertRaises(rr.ReleaseNotFoundError):
            self.registry.approve_release(TENANT_B, 'rel_' + '2' * 24,
                                          actor='bravo-admin')
        b_unchanged = self.registry.get_release(TENANT_B, shared_id)
        self.assertEqual(b_unchanged['status'], 'draft')
        self.assertEqual(b_unchanged['tenant_id'], TENANT_B)
        # A's same id/list/events/rollups never include B values.
        self.assertNotIn('bravo', json.dumps(self.registry.list_releases(TENANT_A)))
        self.assertNotIn('bravo', json.dumps(self.registry.list_events(TENANT_A)))
        b_events = self.registry.list_events(TENANT_B)
        self.assertEqual(b_events['count'], 1)
        self.assertEqual(b_events['items'][0]['tenant_id'], TENANT_B)
        self.assertNotIn('2026-12-22T12:00:01',
                         json.dumps(self.registry.list_events(TENANT_B)))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        # Unknown tenant lookups/mutations are empty/generic same error.
        missing_tenant = 'ten_missing_a456'
        self.assertIsNone(self.registry.get_release(missing_tenant, shared_id))
        self.assertEqual(self.registry.list_releases(missing_tenant)['count'], 0)
        with self.assertRaises(rr.ReleaseNotFoundError) as caught:
            self.registry.approve_release(missing_tenant, shared_id)
        self.assertEqual(str(caught.exception), 'Release record not found')
        # Tenant ids/labels validated, fixed secret-free errors.
        for bad_tenant in (None, '', ' ', 'bad tenant', 'bad\nid', 'x' * 201,
                           3, True):
            with self.assertRaises(rr.ReleaseValidationError) as caught:
                self.registry.list_releases(bad_tenant)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))


class ReleasePersistenceGuardTests(ReleaseBase):
    def test_private_persistence_schema_triggers_memory_and_ast(self):
        created = self.create()
        self.registry.approve_release(
            TENANT_A, created['release_id'], actor=ACTOR_TWO,
            at=BASE + timedelta(minutes=1))
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), '0o600')
        self.assertEqual(oct(self.path.parent.stat().st_mode & 0o777), '0o700')

        with sqlite3.connect(str(self.path)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],
                             'ok')
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({rr.RECORDS_TABLE, rr.EVENTS_TABLE} <= tables)
            columns = {row[1] for row in db.execute(
                'PRAGMA table_info(' + rr.RECORDS_TABLE + ')')}
            self.assertEqual(columns, RECORD_COLUMNS)
            event_columns = {row[1] for row in db.execute(
                'PRAGMA table_info(' + rr.EVENTS_TABLE + ')')}
            self.assertEqual(event_columns, EVENT_COLUMNS)
            self.assertFalse(columns & FORBIDDEN_COLUMNS)
            self.assertFalse(event_columns & FORBIDDEN_COLUMNS)
            triggers = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({
                'trg_pilot_release_registry_no_delete',
                'trg_pilot_release_registry_lifecycle_only',
                'trg_pilot_release_events_no_update',
                'trg_pilot_release_events_no_delete'} <= triggers)
            # Direct tamper triggers reject delete/immutable/illegal updates.
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + rr.RECORDS_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + rr.RECORDS_TABLE + " SET version_label='tamper'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + rr.RECORDS_TABLE + " SET status='rolled_back'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + rr.EVENTS_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + rr.EVENTS_TABLE + " SET actor='tamper'")
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + rr.RECORDS_TABLE).fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + rr.EVENTS_TABLE).fetchone()[0], 2)

        # Reopen persisted private database and verify public state.
        reopened = rr.PilotReleaseRegistry(
            self.path, now=lambda: (BASE + timedelta(minutes=2)).timestamp())
        try:
            fixed = reopened.get_release(TENANT_A, created['release_id'])
            self.assertEqual(fixed['status'], 'approved')
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
            listed = reopened.list_releases(TENANT_A)
            self.assertEqual(listed['count'], 1)
            self.assertEqual(listed['items'][0]['release_id'],
                             created['release_id'])
            rolled = reopened.rollback_release(
                TENANT_A, created['release_id'],
                rollback_target_version_label='previous-version')
            self.assertEqual(rolled['status'], 'rolled_back')
            self.assertEqual(rolled['rollback_target_version_label'],
                             'previous-version')
        finally:
            reopened.close()

        # Mutable clock is used; explicit later at overrides cleanly.
        self.advance(60)
        later = self.create(
            version_label='clock-test', release_id='rel_' + 'd' * 24)
        self.assertEqual(later['created_at'],
                         iso(BASE + timedelta(seconds=60)))
        self.assertTrue(self.clock.calls >= 1)

        # AST import guard: stdlib + existing tenant_auth only, no network or
        # provider/deployment modules; no raw write/read SQL doubles.
        source = Path(rr.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            'collections', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            '__future__', 'tenant_auth'}
        self.assertTrue(imported <= allowed, imported - allowed)
        self.assertIn('tenant_auth', imported)
        for forbidden in ('socket', 'http', 'urllib', 'requests', 'subprocess',
                          'smtplib', 'openai', 'fastapi', 'deploy'):
            self.assertNotIn(forbidden, imported)


if __name__ == '__main__':
    unittest.main()
