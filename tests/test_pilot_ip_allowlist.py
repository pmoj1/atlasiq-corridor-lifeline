"""A339 deterministic synthetic tests for pilot tenant IP allowlist backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real network,
DNS, provider, email, deployment, secrets or package calls. Covers IPv4/IPv6
address and CIDR validation/canonicalization, labels/enabled flags, bounded
entry counts, fail-closed access decisions, deterministic most-specific
matching, tenant isolation, add/remove/enable/disable audit history and
append-only triggers, secret-free non-echoing errors, private persistence and
concurrency, and import/schema/commercial hygiene.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_ip_allowlist as allow

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
SECRET_MARKER = 'SYNTHETIC-A339-SECRET-MARKER-77'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
FIXED_ID_A = 'ipa_' + 'a' * 24
FIXED_ID_B = 'ipa_' + 'b' * 24
FIXED_ID_C = 'ipa_' + 'c' * 24


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0

    def __call__(self):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            return value
        value = f'ipa_{self._index:024x}'
        self._index += 1
        return value


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_context_and_alias(self):
        self.assertEqual(allow.ENTRY_ID_PREFIX, 'ipa_')
        self.assertEqual(allow.DEFAULT_MAX_ENTRIES_PER_TENANT, 256)
        self.assertEqual(allow.HARD_MAX_ENTRIES_PER_TENANT, 1000)
        self.assertEqual(allow.MAX_LABEL_LENGTH, 128)
        self.assertEqual(allow.AUDIT_ACTIONS,
                         ('added', 'removed', 'enabled', 'disabled'))
        self.assertEqual(allow.ACCESS_DECISIONS, ('allowed', 'denied'))
        self.assertEqual(allow.DENIAL_REASONS, (
            'no_policy', 'no_enabled_entries', 'not_allowlisted'))
        self.assertEqual(allow.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(allow.MAX_LIST_LIMIT, 500)
        self.assertIs(allow.PilotIpAllowlist, allow.IpAllowlistStore)
        self.assertIs(allow.PilotIPAllowlist, allow.IpAllowlistStore)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(allow.IpAllowlistValidationError):
                allow.IpAllowlistStore(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(allow.IpAllowlistValidationError):
                allow.IpAllowlistStore(':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 1001):
            with self.assertRaises(allow.IpAllowlistValidationError):
                allow.IpAllowlistStore(
                    ':memory:', max_entries_per_tenant=bad_max)
        custom = allow.IpAllowlistStore(
            ':memory:', max_entries_per_tenant=1)
        self.addCleanup(custom.close)
        self.assertEqual(custom.max_entries_per_tenant, 1)
        custom.add_entry(TENANT_A, '192.0.2.1', 'one')
        with self.assertRaises(allow.IpAllowlistLimitError):
            custom.add_entry(TENANT_A, '192.0.2.2', 'two')

        # Private nested path follows 0700/0600 prepare_private_sqlite rules.
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-policy' / 'pilot.sqlite3'
            with allow.IpAllowlistStore(
                    path, now=FakeClock(BASE)) as store:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                added = store.add_entry(
                    TENANT_A, '192.0.2.10', 'context-managed')
                self.assertRegex(added['entry_id'], allow.ENTRY_ID_PATTERN)
            # Exiting context closes idempotently; closed store refuses work.
            store.close()
            for call in (
                    lambda: store.add_entry(TENANT_A, '192.0.2.11', 'closed'),
                    lambda: store.get_entry(TENANT_A, added['entry_id']),
                    lambda: store.list_entries(TENANT_A),
                    lambda: store.remove_entry(TENANT_A, added['entry_id']),
                    lambda: store.enable_entry(TENANT_A, added['entry_id']),
                    lambda: store.disable_entry(TENANT_A, added['entry_id']),
                    lambda: store.list_events(TENANT_A),
                    lambda: store.list_audit(TENANT_A),
                    lambda: store.check_access(TENANT_A, '192.0.2.10')):
                with self.assertRaises(allow.IpAllowlistStorageError) as caught:
                    call()
                self.assertEqual(str(caught.exception),
                                 'IP allowlist storage is closed')

        # Memory store supports context manager and alias construction.
        with allow.PilotIpAllowlist(
                ':memory:', now=lambda: BASE) as memory:
            entry = memory.add_entry(
                TENANT_A, '2001:db8::1', 'memory')
            self.assertEqual(entry['network'], '2001:db8::1/128')
        with self.assertRaises(allow.IpAllowlistStorageError):
            memory.list_entries(TENANT_A)

        # Invalid/unusable paths fail fixed secret-free storage error.
        for bad_path in (123, '', '.', None):
            with self.assertRaises(allow.IpAllowlistStorageError) as caught:
                allow.IpAllowlistStore(bad_path)
            self.assertEqual(str(caught.exception),
                             'IP allowlist storage unavailable')
        with tempfile.TemporaryDirectory() as raw_tmp:
            directory_as_db = Path(raw_tmp) / 'is-a-directory'
            directory_as_db.mkdir()
            with self.assertRaises(allow.IpAllowlistStorageError):
                allow.IpAllowlistStore(directory_as_db)
            symlink_path = Path(raw_tmp) / 'link.sqlite3'
            target = Path(raw_tmp) / 'target.sqlite3'
            target.write_text('', encoding='utf-8')
            try:
                symlink_path.symlink_to(target)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(allow.IpAllowlistStorageError):
                    allow.IpAllowlistStore(symlink_path)

    def test_add_entry_input_validation_and_secret_free_errors(self):
        store = allow.IpAllowlistStore(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       'ten\nb', 't' * 201, 7, []):
            with self.assertRaises(allow.IpAllowlistValidationError):
                store.add_entry(tenant, '192.0.2.1', 'label')
        for bad_network in (
                None, 4, [], '', 'not-an-ip', '999.0.0.1', '192.0.2.1/33',
                '192.0.2.1/24', '2001:db8::1/129', '2001:db8::/129',
                '192.0.2.0/255.255.255.0', '192.0.2.0/24/24',
                '192.0.2.1/', '/24', ' 192.0.2.1', '192.0.2.1 ',
                '192.0.2.1\n', 'fe80::1%eth0', '192.0.2.1:80',
                '1' * 65, SECRET_MARKER,
                'password=' + SECRET_MARKER,
                '192.0.2.1/token=' + SECRET_MARKER):
            with self.assertRaises(allow.IpAllowlistValidationError) as caught:
                store.add_entry(TENANT_A, bad_network, 'label')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(
                str(caught.exception),
                'network must be a valid IPv4 or IPv6 address or CIDR')
        for bad_label in (
                None, 7, [], '', '   ', 'x' * 129, 'line\nbreak',
                'tab\tlabel', 'nul\x00label', 'del\x7flabel',
                'token=' + SECRET_MARKER, 'api_key: ' + SECRET_MARKER,
                'sk-' + SECRET_MARKER):
            with self.assertRaises(allow.IpAllowlistError) as caught:
                store.add_entry(TENANT_A, '192.0.2.1', bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_enabled in (1, 0, 'true', None, [], {}):
            with self.assertRaises(allow.IpAllowlistValidationError):
                store.add_entry(
                    TENANT_A, '192.0.2.1', 'label', enabled=bad_enabled)
        for bad_actor in (1, [], '', '   ', 'x' * 255, 'bad\nactor'):
            with self.assertRaises(allow.IpAllowlistValidationError):
                store.add_entry(
                    TENANT_A, '192.0.2.1', 'label', actor=bad_actor)
        for extra in ({'api_key': SECRET_MARKER}, {'password': SECRET_MARKER},
                      {'secret': SECRET_MARKER}, {'token': SECRET_MARKER},
                      {'detail': SECRET_MARKER}, {'credentials': SECRET_MARKER}):
            with self.assertRaises(allow.IpAllowlistValidationError) as caught:
                store.add_entry(
                    TENANT_A, '192.0.2.1', 'label', **extra)
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        # No failed validation wrote an entry or audit row.
        self.assertEqual(store.list_entries(TENANT_A), [])
        self.assertEqual(store.list_events(TENANT_A), [])

        # Entry ids and queries validate without echoing malformed inputs.
        for bad_id in (None, '', 'missing', 'ipa_SHORT', SECRET_MARKER, 3):
            with self.assertRaises(allow.IpAllowlistValidationError) as caught:
                store.get_entry(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception), 'entry_id is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_enabled in (1, 0, 'true', [], {}):
            with self.assertRaises(allow.IpAllowlistValidationError):
                store.list_entries(TENANT_A, enabled=bad_enabled)
        self.assertEqual(store.list_entries(TENANT_A, enabled=None), [])

    def test_clock_id_generator_and_access_at_errors_are_secret_free(self):
        for bad_clock_value in (
                math.nan, math.inf, -math.inf, True, False, '1000', None, [],
                '2026-12-21T00:00:00'):
            bad_clock = allow.IpAllowlistStore(
                ':memory:', now=lambda value=bad_clock_value: value,
                id_generator=DeterministicIds())
            self.addCleanup(bad_clock.close)
            with self.assertRaises(allow.IpAllowlistError) as caught:
                bad_clock.add_entry(TENANT_A, '192.0.2.1', 'bad-clock')
            self.assertEqual(str(caught.exception),
                             'IP allowlist clock is invalid')
            self.assertEqual(bad_clock.list_entries(TENANT_A), [])
            self.assertEqual(bad_clock.list_events(TENANT_A), [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        broken_clock = allow.IpAllowlistStore(
            ':memory:', now=raising_clock, id_generator=DeterministicIds())
        self.addCleanup(broken_clock.close)
        with self.assertRaises(allow.IpAllowlistError) as caught:
            broken_clock.add_entry(TENANT_A, '192.0.2.1', 'broken-clock')
        self.assertEqual(str(caught.exception),
                         'IP allowlist clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(broken_clock.list_events(TENANT_A), [])

        bad_generators = (
            lambda: 'bad',
            lambda: 'ipa_' + 'A' * 24,
            lambda: 'ipa_' + '0' * 23,
            lambda: FIXED_ID_A + '0',
            lambda: (_ for _ in ()).throw(
                RuntimeError('id failed ' + SECRET_MARKER)),
        )
        for generator in bad_generators:
            bad_ids = allow.IpAllowlistStore(
                ':memory:', now=FakeClock(BASE), id_generator=generator)
            self.addCleanup(bad_ids.close)
            with self.assertRaises(allow.IpAllowlistError) as caught:
                bad_ids.add_entry(TENANT_A, '192.0.2.1', 'bad-id')
            self.assertEqual(str(caught.exception),
                             'IP allowlist id generator is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(bad_ids.list_entries(TENANT_A), [])
            self.assertEqual(bad_ids.list_events(TENANT_A), [])

        # Repeating the same valid generated id only fails on the second entry
        # and rolls back without writing the second entry or its event.
        dup_ids = allow.IpAllowlistStore(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda: FIXED_ID_A)
        self.addCleanup(dup_ids.close)
        first = dup_ids.add_entry(TENANT_A, '192.0.2.1', 'first')
        self.assertEqual(first['entry_id'], FIXED_ID_A)
        with self.assertRaises(allow.IpAllowlistStorageError) as caught:
            dup_ids.add_entry(TENANT_A, '192.0.2.2', 'second')
        self.assertEqual(str(caught.exception),
                         'Could not allocate allowlist entry id')
        self.assertEqual(len(dup_ids.list_entries(TENANT_A)), 1)
        self.assertEqual(len(dup_ids.list_events(TENANT_A)), 1)

        # Explicit access-check evaluation timestamps must be aware and clean.
        for bad_at in (
                'bad', datetime(2026, 12, 21), True, [], SECRET_MARKER,
                '2026-12-21T00:00:00'):
            with self.assertRaises(allow.IpAllowlistValidationError) as caught:
                dup_ids.check_access(TENANT_A, '192.0.2.1', at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))


class EntryLifecycleAndAuditTests(unittest.TestCase):
    def test_add_canonicalization_duplicates_listing_and_bounded_count(self):
        clock = FakeClock(BASE)
        store = allow.IpAllowlistStore(
            ':memory:', now=clock, max_entries_per_tenant=4,
            id_generator=DeterministicIds())
        self.addCleanup(store.close)
        first = store.add_entry(
            TENANT_A, '203.0.113.7', '  Office VPN  ')
        self.assertEqual(first, {
            'tenant_id': TENANT_A,
            'entry_id': 'ipa_' + '0' * 24,
            'network': '203.0.113.7/32',
            'ip_version': 4,
            'prefix_length': 32,
            'label': 'Office VPN',
            'enabled': True,
            'created_at': '2026-12-21T00:00:00.000000+00:00',
            'updated_at': '2026-12-21T00:00:00.000000+00:00',
        })
        second = store.add_entry(
            TENANT_A, '198.51.100.0/24', 'Branch', enabled=False)
        third = store.add_entry(
            TENANT_A, '2001:0db8:0000::/48', 'Datacentre')
        fourth = store.add_entry(
            TENANT_A, '2001:db8::1', 'Jump host', enabled=True)
        self.assertEqual(second['network'], '198.51.100.0/24')
        self.assertEqual(second['ip_version'], 4)
        self.assertEqual(second['prefix_length'], 24)
        self.assertFalse(second['enabled'])
        self.assertEqual(third['network'], '2001:db8::/48')
        self.assertEqual(third['ip_version'], 6)
        self.assertEqual(third['prefix_length'], 48)
        self.assertEqual(fourth['network'], '2001:db8::1/128')
        self.assertEqual(fourth['prefix_length'], 128)

        # Canonical duplicates conflict per tenant even when disabled, with no
        # partial row/event write; canonical duplicate in another tenant is fine.
        for duplicate_network in (
                '203.0.113.7/32', '203.0.113.7',
                '198.51.100.0/24', '2001:0db8::/48'):
            with self.assertRaises(allow.IpAllowlistConflictError) as caught:
                store.add_entry(TENANT_A, duplicate_network, 'Duplicate')
            self.assertEqual(str(caught.exception),
                             'Allowlist entry already exists')
        events_before = len(store.list_events(TENANT_A))
        self.assertEqual(events_before, 4)
        other = store.add_entry(
            TENANT_B, '203.0.113.7', 'Independent tenant')
        self.assertEqual(other['network'], '203.0.113.7/32')
        self.assertEqual(other['tenant_id'], TENANT_B)

        # Deterministic ordering: IPv4 then IPv6, canonical network string.
        listed = store.list_entries(TENANT_A)
        self.assertEqual([item['network'] for item in listed], [
            '198.51.100.0/24', '203.0.113.7/32',
            '2001:db8::/48', '2001:db8::1/128',
        ])
        self.assertEqual([item['enabled'] for item in
                          store.list_entries(TENANT_A, enabled=True)],
                         [True, True, True])
        self.assertEqual([item['network'] for item in
                          store.list_entries(TENANT_A, enabled=False)],
                         ['198.51.100.0/24'])
        self.assertEqual([item['network'] for item in
                          store.list_entries(TENANT_B)],
                         ['203.0.113.7/32'])
        # Fourth entry filled the tenant quota; conflict attempts added nothing.
        self.assertEqual(len(listed), 4)
        self.assertEqual(len(store.list_events(TENANT_A)), 4)
        with self.assertRaises(allow.IpAllowlistLimitError) as caught:
            store.add_entry(TENANT_A, '192.0.2.0/24', 'Over limit')
        self.assertEqual(str(caught.exception),
                         'Allowlist entry limit reached')
        self.assertEqual(len(store.list_entries(TENANT_A)), 4)
        self.assertEqual(len(store.list_events(TENANT_A)), 4)
        # Freeing a slot by removal permits a new add, while B is independent.
        removed = store.remove_entry(
            TENANT_A, second['entry_id'], actor='admin')
        self.assertEqual(removed['network'], '198.51.100.0/24')
        replacement = store.add_entry(
            TENANT_A, '192.0.2.0/24', 'Replacement')
        self.assertEqual(replacement['network'], '192.0.2.0/24')
        self.assertEqual(len(store.list_entries(TENANT_A)), 4)
        self.assertEqual(len(store.list_events(TENANT_A)), 6)
        self.assertEqual(len(store.list_entries(TENANT_B)), 1)

    def test_enable_disable_remove_idempotency_audit_snapshots_and_triggers(self):
        clock = FakeClock(BASE)
        store = allow.IpAllowlistStore(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        added = store.add_entry(
            TENANT_A, '2001:db8:1::/64', '  Synthetic site  ',
            actor='alice')
        self.assertEqual(added['created_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.assertEqual(added['updated_at'], added['created_at'])

        # Enabling an already enabled entry is an idempotent no-op: unchanged
        # timestamps, no clock call needed, no extra event.
        clock.value = BASE + 10 * SECOND
        same_enable = store.enable_entry(
            TENANT_A, added['entry_id'], actor='alice')
        self.assertEqual(same_enable, added)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        # Disabling changes updated_at only, logs actor/snapshot and timestamp.
        clock.value = BASE + 20 * SECOND
        disabled = store.disable_entry(
            TENANT_A, added['entry_id'], actor='bob')
        self.assertFalse(disabled['enabled'])
        self.assertEqual(disabled['created_at'], added['created_at'])
        self.assertEqual(disabled['updated_at'],
                         '2026-12-21T00:00:20.000000+00:00')
        self.assertEqual(disabled['network'], added['network'])
        self.assertEqual(disabled['label'], 'Synthetic site')
        # Repeating disable is a no-op returning the same current record.
        clock.value = BASE + 25 * SECOND
        same_disable = store.disable_entry(
            TENANT_A, added['entry_id'], actor='different-actor')
        self.assertEqual(same_disable, disabled)
        self.assertEqual(len(store.list_events(TENANT_A)), 2)

        # Secret-like actor text is redacted; valid actor metadata retained.
        clock.value = BASE + 30 * SECOND
        secret_actor = 'password=' + SECRET_MARKER
        enabled = store.enable_entry(
            TENANT_A, added['entry_id'], actor=secret_actor)
        self.assertTrue(enabled['enabled'])
        self.assertEqual(enabled['updated_at'],
                         '2026-12-21T00:00:30.000000+00:00')

        clock.value = BASE + 40 * SECOND
        removed = store.remove_entry(
            TENANT_A, added['entry_id'], actor='carol')
        self.assertEqual(removed, enabled)
        self.assertIsNone(store.get_entry(TENANT_A, added['entry_id']))
        self.assertEqual(store.list_entries(TENANT_A), [])
        # Missing/repeated/foreign mutations raise the generic not-found error.
        for call in (
                lambda: store.remove_entry(TENANT_A, added['entry_id']),
                lambda: store.enable_entry(TENANT_A, added['entry_id']),
                lambda: store.disable_entry(TENANT_A, added['entry_id']),
                lambda: store.remove_entry(TENANT_B, added['entry_id'])):
            with self.assertRaises(allow.IpAllowlistNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Allowlist entry not found')

        events = store.list_events(TENANT_A)
        self.assertEqual([event['action'] for event in events],
                         ['added', 'disabled', 'enabled', 'removed'])
        self.assertEqual([event['actor'] for event in events],
                         ['alice', 'bob', allow.REDACTED, 'carol'])
        self.assertEqual([event['enabled'] for event in events],
                         [True, False, True, True])
        self.assertEqual([event['at'] for event in events], [
            '2026-12-21T00:00:00.000000+00:00',
            '2026-12-21T00:00:20.000000+00:00',
            '2026-12-21T00:00:30.000000+00:00',
            '2026-12-21T00:00:40.000000+00:00',
        ])
        self.assertEqual([event['event_id'] for event in events], [1, 2, 3, 4])
        for event in events:
            self.assertEqual(event['tenant_id'], TENANT_A)
            self.assertEqual(event['entry_id'], added['entry_id'])
            self.assertEqual(event['network'], '2001:db8:1::/64')
            self.assertEqual(event['ip_version'], 6)
            self.assertEqual(event['prefix_length'], 64)
            self.assertEqual(event['label'], 'Synthetic site')
        self.assertNotIn(SECRET_MARKER, json.dumps(events, sort_keys=True))
        # Pagination and alias return only own-tenant events chronologically.
        page = store.list_events(TENANT_A, limit=2, offset=1)
        self.assertEqual([event['action'] for event in page],
                         ['disabled', 'enabled'])
        self.assertEqual(store.list_audit(TENANT_A), events)
        self.assertEqual(store.list_events(TENANT_B), [])
        self.assertEqual(store.list_audit('tenant_unknown'), [])
        for bad_limit in (0, 501, True, 1.5, '2'):
            with self.assertRaises(allow.IpAllowlistValidationError):
                store.list_events(TENANT_A, limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(allow.IpAllowlistValidationError):
                store.list_events(TENANT_A, offset=bad_offset)
        # Removing then re-adding same network yields new id and fresh history.
        clock.value = BASE + 50 * SECOND
        readded = store.add_entry(
            TENANT_A, '2001:db8:1::/64', 'Second visit', actor='dave')
        self.assertNotEqual(readded['entry_id'], added['entry_id'])
        actions = [event['action'] for event in store.list_events(TENANT_A)]
        self.assertEqual(actions, ['added', 'disabled', 'enabled', 'removed',
                                   'added'])
        self.assertEqual(len(store.list_events(TENANT_A)), 5)

        # Audit events are append-only at SQLite level and entry identity fields
        # are immutable; failed direct mutations leave rows/events unchanged.
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_ip_allowlist_events SET actor=? WHERE event_id=1',
                ('mallory',))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_ip_allowlist_events WHERE event_id=1')
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_ip_allowlist_entries'
                ' SET network=? WHERE tenant_id=? AND entry_id=?',
                ('192.0.2.0/24', TENANT_A, readded['entry_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_ip_allowlist_entries'
                ' SET label=? WHERE tenant_id=? AND entry_id=?',
                ('tampered', TENANT_A, readded['entry_id']))
        store._db.rollback()
        self.assertEqual(store.list_events(TENANT_A), events + [
            {**events[0], 'event_id': 5, 'entry_id': readded['entry_id'],
             'action': 'added', 'actor': 'dave',
             'network': '2001:db8:1::/64', 'prefix_length': 64,
             'label': 'Second visit', 'enabled': True,
             'at': '2026-12-21T00:00:50.000000+00:00'}
        ])
        self.assertEqual(store.get_entry(
            TENANT_A, readded['entry_id'])['label'], 'Second visit')


class AccessCheckFailClosedTests(unittest.TestCase):
    def test_no_policy_disabled_not_allowlisted_exact_versions_and_errors(self):
        clock = FakeClock(BASE)
        store = allow.IpAllowlistStore(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        # Unknown/missing tenant with no policy fails closed.
        no_policy = store.check_access(TENANT_A, '203.0.113.10')
        self.assertEqual(no_policy, {
            'tenant_id': TENANT_A,
            'client_ip': '203.0.113.10',
            'ip_version': 4,
            'allowed': False,
            'decision': 'denied',
            'reason': 'no_policy',
            'fail_closed': True,
            'matched_entry_id': None,
            'matched_network': None,
            'matched_label': None,
            'enabled_entry_count': 0,
            'total_entry_count': 0,
            'evaluated_at': '2026-12-21T00:00:00.000000+00:00',
        })
        self.assertFalse(store.is_allowed(TENANT_A, '203.0.113.10'))

        # Disabled entries never allow and count as no enabled policy.
        disabled = store.add_entry(
            TENANT_A, '203.0.113.10', 'Disabled exact', enabled=False)
        denied_disabled = store.check_access(TENANT_A, '203.0.113.10')
        self.assertFalse(denied_disabled['allowed'])
        self.assertEqual(denied_disabled['decision'], 'denied')
        self.assertEqual(denied_disabled['reason'], 'no_enabled_entries')
        self.assertEqual(denied_disabled['total_entry_count'], 1)
        self.assertEqual(denied_disabled['enabled_entry_count'], 0)
        self.assertIsNone(denied_disabled['matched_entry_id'])

        # Enabled IPv4 CIDR matches; disabled same-subnet entry remains unused.
        clock.value = BASE + 5 * SECOND
        cidr = store.add_entry(
            TENANT_A, '203.0.113.0/24', 'Office /24', enabled=True)
        allowed = store.check_access(TENANT_A, '203.0.113.10')
        self.assertEqual(allowed['allowed'], True)
        self.assertEqual(allowed['decision'], 'allowed')
        self.assertEqual(allowed['reason'], 'matched_entry')
        self.assertTrue(allowed['fail_closed'])
        self.assertEqual(allowed['matched_entry_id'], cidr['entry_id'])
        self.assertEqual(allowed['matched_network'], '203.0.113.0/24')
        self.assertEqual(allowed['matched_label'], 'Office /24')
        self.assertEqual(allowed['enabled_entry_count'], 1)
        self.assertEqual(allowed['total_entry_count'], 2)
        self.assertEqual(allowed['evaluated_at'],
                         '2026-12-21T00:00:05.000000+00:00')
        self.assertTrue(store.is_allowed(TENANT_A, '203.0.113.10'))
        self.assertNotEqual(allowed['matched_entry_id'],
                            disabled['entry_id'])

        # Enabled policy exists but address/version does not match.
        nonmatch = store.check_access(TENANT_A, '198.51.100.10')
        self.assertFalse(nonmatch['allowed'])
        self.assertEqual(nonmatch['reason'], 'not_allowlisted')
        self.assertEqual(nonmatch['enabled_entry_count'], 1)
        self.assertEqual(nonmatch['total_entry_count'], 2)
        self.assertIsNone(nonmatch['matched_entry_id'])
        v6_nonmatch = store.check_access(TENANT_A, '2001:0db8::1')
        self.assertFalse(v6_nonmatch['allowed'])
        self.assertEqual(v6_nonmatch['reason'], 'not_allowlisted')
        self.assertEqual(v6_nonmatch['client_ip'], '2001:db8::1')
        self.assertEqual(v6_nonmatch['ip_version'], 6)

        # Adding an IPv6 CIDR allows canonicalized IPv6 inputs deterministically.
        clock.value = BASE + 8 * SECOND
        v6_entry = store.add_entry(
            TENANT_A, '2001:db8::/32', 'IPv6 estate')
        v6_allowed = store.check_access(TENANT_A, '2001:0DB8:0:0::1')
        self.assertTrue(v6_allowed['allowed'])
        self.assertEqual(v6_allowed['client_ip'], '2001:db8::1')
        self.assertEqual(v6_allowed['ip_version'], 6)
        self.assertEqual(v6_allowed['matched_entry_id'],
                         v6_entry['entry_id'])
        self.assertEqual(v6_allowed['matched_network'], '2001:db8::/32')
        self.assertEqual(v6_allowed['evaluated_at'],
                         '2026-12-21T00:00:08.000000+00:00')

        # IPv4 and IPv4-mapped IPv6 are distinct versions with no fallback.
        store.add_entry(TENANT_A, '192.0.2.1', 'IPv4 loop')
        mapped_text = str(ipaddress.IPv6Address('::ffff:192.0.2.1'))
        mapped_entry = store.add_entry(
            TENANT_A, mapped_text, 'IPv4-mapped v6')
        v4_result = store.check_access(TENANT_A, '192.0.2.1')
        self.assertEqual(v4_result['matched_network'], '192.0.2.1/32')
        self.assertEqual(v4_result['ip_version'], 4)
        mapped_result = store.check_access(TENANT_A, mapped_text)
        self.assertEqual(mapped_result['matched_entry_id'],
                         mapped_entry['entry_id'])
        self.assertEqual(mapped_result['matched_network'],
                         f'{mapped_text}/128')
        self.assertEqual(mapped_result['ip_version'], 6)

        # Tenant B has its own policy; tenant A's matching entry never applies.
        store.add_entry(TENANT_B, '198.51.100.0/24', 'Tenant B only')
        tenant_b = store.check_access(TENANT_B, '203.0.113.10')
        self.assertFalse(tenant_b['allowed'])
        self.assertEqual(tenant_b['reason'], 'not_allowlisted')
        self.assertEqual(tenant_b['total_entry_count'], 1)
        unknown = store.check_access('tenant_gamma', '203.0.113.10')
        self.assertFalse(unknown['allowed'])
        self.assertEqual(unknown['reason'], 'no_policy')

        # Malformed client IPs are rejected with fixed secret-free messages.
        for bad_client in (
                None, 123, [], '', '203.0.113.0/24', '203.0.113.1:80',
                '[2001:db8::1]', 'fe80::1%eth0', ' 203.0.113.1',
                '203.0.113.1 ', '203.0.113.1\n', '999.0.0.1', '1' * 65,
                'password=' + SECRET_MARKER, SECRET_MARKER):
            with self.assertRaises(allow.IpAllowlistValidationError) as caught:
                store.check_access(TENANT_A, bad_client)
            self.assertEqual(str(caught.exception),
                             'client_ip must be a valid IPv4 or IPv6 address')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertTrue(store.is_allowed(TENANT_A, '203.0.113.10'))

    def test_most_specific_deterministic_match_and_explicit_evaluation_at(self):
        clock = FakeClock(BASE)
        store = allow.IpAllowlistStore(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        entries = {}
        for network in (
                '10.20.30.0/24', '10.0.0.0/8', '10.20.30.40/32',
                '10.20.0.0/16', '2001:db8::/32', '2001:db8:1::/48',
                '2001:db8:1::5/128'):
            added = store.add_entry(TENANT_A, network, f'entry {network}')
            entries[added['network']] = added
        expectations = (
            ('10.20.30.40', '10.20.30.40/32'),
            ('10.20.30.41', '10.20.30.0/24'),
            ('10.20.5.5', '10.20.0.0/16'),
            ('10.1.2.3', '10.0.0.0/8'),
            ('2001:db8:1::5', '2001:db8:1::5/128'),
            ('2001:db8:1::6', '2001:db8:1::/48'),
            ('2001:db8:2::6', '2001:db8::/32'),
        )
        for client_ip, expected_network in expectations:
            with self.subTest(client_ip=client_ip):
                result = store.check_access(TENANT_A, client_ip)
                self.assertTrue(result['allowed'])
                self.assertEqual(result['matched_network'], expected_network)
                self.assertEqual(result['matched_entry_id'],
                                 entries[expected_network]['entry_id'])
                self.assertEqual(result['matched_label'],
                                 f'entry {expected_network}')
                # Repeated evaluation is fully deterministic.
                self.assertEqual(
                    store.check_access(TENANT_A, client_ip), result)
        self.assertFalse(store.check_access(TENANT_A, '11.0.0.1')['allowed'])
        self.assertFalse(store.check_access(TENANT_A, '2001:db9::1')['allowed'])

        # A disabled more-specific entry never shadows an enabled CIDR match.
        store.add_entry(TENANT_A, '192.0.2.0/24', 'enabled cidr')
        store.add_entry(
            TENANT_A, '192.0.2.10/32', 'disabled host', enabled=False)
        result = store.check_access(TENANT_A, '192.0.2.10')
        self.assertTrue(result['allowed'])
        self.assertEqual(result['matched_network'], '192.0.2.0/24')
        self.assertEqual(result['matched_label'], 'enabled cidr')

        # Explicit aware at overrides clock for evaluated_at; offset normalized.
        plus8 = timezone(timedelta(hours=8))
        explicit = (BASE + 15 * SECOND).astimezone(plus8)
        result = store.check_access(
            TENANT_A, '10.20.30.40', at=explicit)
        self.assertEqual(result['evaluated_at'],
                         '2026-12-21T00:00:15.000000+00:00')
        self.assertEqual(result['allowed'], True)
        self.assertEqual(clock.value, BASE)


class IsolationConcurrencyPersistenceTests(unittest.TestCase):
    def test_strict_tenant_isolation_persistence_reopen_and_schema_hygiene(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-ip-policy' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            ids = DeterministicIds([
                FIXED_ID_A, FIXED_ID_A, FIXED_ID_B, FIXED_ID_C])
            store = allow.IpAllowlistStore(
                path, now=clock, id_generator=ids)
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            # Same entry_id string can exist independently in two tenants.
            a = store.add_entry(
                TENANT_A, '203.0.113.0/24', 'Alpha office', actor='alpha-ops')
            b = store.add_entry(
                TENANT_B, '198.51.100.0/24', 'Beta office', actor='beta-ops')
            self.assertEqual(a['entry_id'], FIXED_ID_A)
            self.assertEqual(b['entry_id'], FIXED_ID_A)
            self.assertEqual(store.get_entry(TENANT_A, FIXED_ID_A), a)
            self.assertEqual(store.get_entry(TENANT_B, FIXED_ID_A), b)
            self.assertIsNone(store.get_entry('tenant_gamma', FIXED_ID_A))

            # Mutating via tenant A never changes tenant B's same-id entry.
            clock.value = BASE + 10 * SECOND
            disabled_a = store.disable_entry(
                TENANT_A, FIXED_ID_A, actor='alpha-admin')
            self.assertFalse(disabled_a['enabled'])
            self.assertEqual(store.get_entry(TENANT_B, FIXED_ID_A),
                             b)
            self.assertFalse(store.check_access(
                TENANT_A, '203.0.113.5')['allowed'])
            self.assertEqual(store.check_access(
                TENANT_A, '203.0.113.5')['reason'], 'no_enabled_entries')
            self.assertTrue(store.check_access(
                TENANT_B, '198.51.100.5')['allowed'])
            self.assertFalse(store.check_access(
                TENANT_B, '203.0.113.5')['allowed'])
            self.assertTrue(store.is_allowed(TENANT_B, '198.51.100.5'))

            clock.value = BASE + 20 * SECOND
            enabled_a = store.enable_entry(
                TENANT_A, FIXED_ID_A, actor='alpha-admin')
            self.assertTrue(enabled_a['enabled'])
            self.assertEqual(store.get_entry(TENANT_B, FIXED_ID_A),
                             b)
            self.assertEqual([item['tenant_id'] for item in
                              store.list_entries(TENANT_A)], [TENANT_A])
            self.assertTrue(all(
                event['tenant_id'] == TENANT_A
                for event in store.list_events(TENANT_A)))
            self.assertTrue(all(
                event['tenant_id'] == TENANT_B
                for event in store.list_events(TENANT_B)))

            # Foreign/missing generic not-found errors do not leak or mutate.
            missing_id = FIXED_ID_C
            for tenant, entry_id in (
                    (TENANT_A, missing_id), (TENANT_B, missing_id),
                    ('tenant_gamma', FIXED_ID_A)):
                with self.assertRaises(allow.IpAllowlistNotFoundError) as caught:
                    store.remove_entry(tenant, entry_id, actor='attacker')
                self.assertEqual(str(caught.exception),
                                 'Allowlist entry not found')
            with self.assertRaises(allow.IpAllowlistNotFoundError):
                store.disable_entry(TENANT_B, missing_id)
            self.assertIsNotNone(store.get_entry(TENANT_B, FIXED_ID_A))

            clock.value = BASE + 30 * SECOND
            removed_a = store.remove_entry(
                TENANT_A, FIXED_ID_A, actor='alpha-admin')
            self.assertTrue(removed_a['enabled'])
            self.assertIsNone(store.get_entry(TENANT_A, FIXED_ID_A))
            self.assertEqual(store.get_entry(TENANT_B, FIXED_ID_A), b)
            self.assertEqual(store.check_access(
                TENANT_A, '203.0.113.5')['reason'], 'no_policy')
            self.assertTrue(store.check_access(
                TENANT_B, '198.51.100.5')['allowed'])
            # Re-add own tenant under a new id after foreign id remains in use.
            clock.value = BASE + 40 * SECOND
            readded_a = store.add_entry(
                TENANT_A, '203.0.113.0/24', 'Alpha second', actor='alpha-ops')
            self.assertEqual(readded_a['entry_id'], FIXED_ID_B)

            # Rejected secret-like registration leaves no marker in DB bytes.
            with self.assertRaises(allow.IpAllowlistSecretError) as caught:
                store.add_entry(
                    TENANT_A, '192.0.2.0/24',
                    'token=' + SECRET_MARKER)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            # Also exercise redacted actor persistence before raw byte check.
            clock.value = BASE + 50 * SECOND
            store.disable_entry(
                TENANT_A, FIXED_ID_B,
                actor='api_key=' + SECRET_MARKER)
            events_a = store.list_events(TENANT_A)
            self.assertEqual(events_a[-1]['actor'], allow.REDACTED)

            # Schema contains only safe columns; no credential/detail columns.
            columns = set()
            for table in (allow.ENTRIES_TABLE, allow.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in ('secret', 'credential', 'password', 'token',
                              'cookie', 'authorization', 'api_key', 'detail',
                              'header', 'forwarded'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'entry_id', 'network', 'ip_version',
                'prefix_length', 'label', 'enabled', 'created_at',
                'updated_at', 'event_id', 'action', 'actor', 'at',
            })

            # Close twice idempotently; reopen sees entries/events/access policy.
            store.close()
            store.close()
            raw_bytes = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'), raw_bytes)

            reopened = allow.IpAllowlistStore(
                path, now=lambda: BASE + 60 * SECOND)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_entry(TENANT_A, FIXED_ID_B),
                             store_entry_after_disable(readded_a, events_a[-1]))
            self.assertEqual(reopened.get_entry(TENANT_B, FIXED_ID_A), b)
            self.assertEqual(reopened.list_events(TENANT_A), events_a)
            tenant_b_events = reopened.list_events(TENANT_B)
            self.assertEqual(len(tenant_b_events), 1)
            self.assertEqual(tenant_b_events[0], {
                'event_id': 2,
                'tenant_id': TENANT_B,
                'entry_id': FIXED_ID_A,
                'action': 'added',
                'actor': 'beta-ops',
                'network': '198.51.100.0/24',
                'ip_version': 4,
                'prefix_length': 24,
                'label': 'Beta office',
                'enabled': True,
                'at': '2026-12-21T00:00:00.000000+00:00',
            })
            self.assertEqual(reopened.check_access(
                TENANT_A, '203.0.113.9')['reason'], 'no_enabled_entries')
            self.assertTrue(reopened.check_access(
                TENANT_B, '198.51.100.9')['allowed'])

            # Raw DB never carries a secret marker, including after redaction.
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

    def test_concurrent_duplicate_adds_limit_and_events_serialize(self):
        store = allow.IpAllowlistStore(
            ':memory:', now=FakeClock(BASE), max_entries_per_tenant=3)
        self.addCleanup(store.close)

        def add(tenant, network):
            return store.add_entry(tenant, network, f'label {network}')

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(add, TENANT_A, '192.0.2.0/24')
                       for _ in range(12)]
            successes = 0
            conflicts = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except allow.IpAllowlistConflictError:
                    conflicts += 1
        self.assertEqual((successes, conflicts), (1, 11))
        self.assertEqual(len(store.list_entries(TENANT_A)), 1)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        # Fill remaining two slots concurrently; only two succeed and all
        # failures are limit errors with no partial rows/events.
        with ThreadPoolExecutor(max_workers=8) as pool:
            fill_futures = [pool.submit(
                add, TENANT_A, f'198.51.100.{index}')
                for index in range(2)]
            filled = [future.result() for future in fill_futures]
        self.assertEqual(len({item['entry_id'] for item in filled}), 2)
        with ThreadPoolExecutor(max_workers=8) as pool:
            over_futures = [pool.submit(
                add, TENANT_A, f'203.0.113.{index}')
                for index in range(10)]
            limit_errors = 0
            for future in over_futures:
                try:
                    future.result()
                except allow.IpAllowlistLimitError:
                    limit_errors += 1
        self.assertEqual(limit_errors, 10)
        self.assertEqual(len(store.list_entries(TENANT_A)), 3)
        self.assertEqual(len(store.list_events(TENANT_A)), 3)
        # Bounded limit is per tenant; another tenant still has its own slots.
        with ThreadPoolExecutor(max_workers=4) as pool:
            b_results = list(pool.map(
                lambda index: add(TENANT_B, f'10.0.0.{index}'),
                range(3)))
        self.assertEqual(len(b_results), 3)
        self.assertEqual(len(store.list_entries(TENANT_B)), 3)
        self.assertEqual(len(store.list_events(TENANT_B)), 3)
        # Concurrent disable/enable/remove on one tenant entry serializes.
        entry_id = store.list_entries(TENANT_A)[0]['entry_id']
        with ThreadPoolExecutor(max_workers=6) as pool:
            mutation_results = list(pool.map(
                lambda index: (
                    store.disable_entry(TENANT_A, entry_id)
                    if index % 2 else store.enable_entry(TENANT_A, entry_id)),
                range(12)))
        self.assertEqual(len(mutation_results), 12)
        self.assertIn(store.get_entry(TENANT_A, entry_id)['enabled'],
                      (True, False))
        self.assertEqual(store.remove_entry(
            TENANT_A, entry_id)['entry_id'], entry_id)
        self.assertIsNone(store.get_entry(TENANT_A, entry_id))


def store_entry_after_disable(readded, disable_event):
    """Expected public entry snapshot after a disable audit event."""
    return {
        **readded,
        'enabled': bool(disable_event['enabled']),
        'updated_at': disable_event['at'],
    }


class ClockHygieneAndExternalActionTests(unittest.TestCase):
    def test_clock_input_formats_and_import_schema_commercial_hygiene(self):
        # Datetime clock with non-UTC offset normalizes to UTC ISO.
        plus8 = timezone(timedelta(hours=8))
        aware_clock = allow.IpAllowlistStore(
            ':memory:', now=lambda: BASE.astimezone(plus8),
            id_generator=DeterministicIds())
        self.addCleanup(aware_clock.close)
        entry = aware_clock.add_entry(
            TENANT_A, '192.0.2.1', 'aware clock')
        self.assertEqual(entry['created_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        # Numeric epoch and ISO string clock outputs are also accepted.
        epoch_clock = allow.IpAllowlistStore(
            ':memory:', now=lambda: BASE.timestamp(),
            id_generator=DeterministicIds())
        self.addCleanup(epoch_clock.close)
        self.assertEqual(epoch_clock.add_entry(
            TENANT_A, '192.0.2.1', 'epoch')['updated_at'],
            '2026-12-21T00:00:00.000000+00:00')
        iso_clock = allow.IpAllowlistStore(
            ':memory:', now=lambda: '2026-12-21T08:00:00+08:00',
            id_generator=DeterministicIds())
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.add_entry(
            TENANT_A, '192.0.2.1', 'iso')['updated_at'],
            '2026-12-21T00:00:00.000000+00:00')
        # Naive datetime clock output fails fixed secret-free error.
        naive_clock = allow.IpAllowlistStore(
            ':memory:', now=lambda: datetime(2026, 12, 21),
            id_generator=DeterministicIds())
        self.addCleanup(naive_clock.close)
        with self.assertRaises(allow.IpAllowlistError) as caught:
            naive_clock.add_entry(TENANT_A, '192.0.2.1', 'naive')
        self.assertEqual(str(caught.exception),
                         'IP allowlist clock is invalid')
        self.assertEqual(naive_clock.list_events(TENANT_A), [])

        source = Path(allow.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        allowed_imports = {
            '__future__', 'datetime', 'ipaddress', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed_imports,
                             imported - allowed_imports)
        for forbidden in (
                'urllib', 'http', 'socket', 'ssl', 'smtplib', 'subprocess',
                'requests', 'ftplib', 'telnetlib', 'dns', 'asyncio',
                'urllib.request', 'http.client'):
            self.assertFalse(any(
                name == forbidden or name.startswith(forbidden + '.')
                for name in imported), (forbidden, imported))
        # No external-call keyword/name usage compiled into module functions.
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = (func.id if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute)
                        else '')
                self.assertNotIn(name.lower(), {
                    'urlopen', 'request', 'getaddrinfo', 'create_connection',
                    'socket', 'sendmail', 'popen', 'system',
                    'run', 'check_output', 'exec', 'eval',
                }, name)

        # Records expose no commercial/pricing markers and JSON-serialize safely.
        report = {
            'entries': aware_clock.list_entries(TENANT_A),
            'events': aware_clock.list_events(TENANT_A),
            'access': aware_clock.check_access(TENANT_A, '192.0.2.1'),
        }
        blob = json.dumps(report, sort_keys=True, allow_nan=False).lower()
        for marker in ('price', 'pricing', 'currency', 'billing', 'invoice',
                       'payment', 'revenue', '$', 'usd', 'email', 'customer'):
            self.assertNotIn(marker, blob)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertTrue(report['access']['allowed'])
        self.assertEqual(set(report['access']), {
            'tenant_id', 'client_ip', 'ip_version', 'allowed', 'decision',
            'reason', 'fail_closed', 'matched_entry_id', 'matched_network',
            'matched_label', 'enabled_entry_count', 'total_entry_count',
            'evaluated_at',
        })


if __name__ == '__main__':
    unittest.main()
