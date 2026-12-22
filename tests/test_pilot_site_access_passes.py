"""A392 deterministic synthetic tests for pilot site access pass registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real people,
personal data, identity/credential/background-check systems, access-control
devices, customers, prices, network, email, provider, deployment, secrets or
package calls. Covers caller-supplied role/site/type label passes, valid-from/
valid-to UTC windows, issued->active->suspended/revoked/expired lifecycle,
entry/exit event log and check-in state, strict tenant isolation, list filters/
pagination/status summary, append-only history/no-delete triggers, private
persistence/reopen, concurrency/id collisions, clock formats, secret/PII-free
non-echoing errors, and label-only honesty hygiene.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_site_access_passes as passes

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
MICRO = timedelta(microseconds=1)
SECRET_MARKER = 'SYNTHETIC-A392-SECRET-MARKER-73'
PII_MARKER = 'synthetic.person@example.invalid'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
SAP_A = 'sap_' + 'a' * 24
SAP_B = 'sap_' + 'b' * 24


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._counts = {}

    def __call__(self, prefix):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        index = self._counts.get(prefix, 0)
        self._counts[prefix] = index + 1
        return prefix + f'{index:024x}'


def iso(instant):
    return instant.isoformat(timespec='microseconds')


def pass_payload(**overrides):
    value = {
        'site_label': 'Synthetic Site A',
        'holder_role_label': 'synthetic-role-driver',
        'pass_type_label': 'Synthetic Access Type A',
        'valid_from': BASE,
        'valid_to': BASE + 8 * HOUR,
    }
    value.update(overrides)
    return value


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_aliases_bounds(self):
        self.assertEqual(passes.PASSES_TABLE, 'pilot_site_access_passes')
        self.assertEqual(passes.EVENTS_TABLE,
                         'pilot_site_access_pass_events')
        self.assertEqual(passes.PASS_ID_PREFIX, 'sap_')
        self.assertEqual(passes.PASS_ID_PATTERN, r'^sap_[0-9a-f]{24}$')
        self.assertEqual(passes.RAW_STATUSES,
                         ('issued', 'active', 'suspended', 'revoked'))
        self.assertEqual(passes.PASS_STATUSES, (
            'issued', 'active', 'suspended', 'expired', 'revoked'))
        self.assertEqual(passes.LEGAL_TRANSITIONS, {
            'issued': ('active', 'revoked'),
            'active': ('suspended', 'revoked'),
            'suspended': ('active', 'revoked'),
            'revoked': (),
        })
        self.assertEqual(passes.EVENT_ACTIONS, (
            'created', 'status_changed', 'entry', 'exit'))
        self.assertEqual(passes.ENTRY_EXIT_ACTIONS, ('entry', 'exit'))
        self.assertEqual(passes.DEFAULT_MAX_PASSES_PER_TENANT, 1000)
        self.assertEqual(passes.HARD_MAX_PASSES_PER_TENANT, 5000)
        self.assertEqual(passes.MAX_LIST_LIMIT, 500)
        self.assertEqual(passes.MAX_LIST_OFFSET, 100000)
        self.assertIn('not a verified identity', passes.LABEL_ONLY_NOTICE)
        self.assertIs(passes.SiteAccessPassRegistry,
                      passes.PilotSiteAccessPassRegistry)
        self.assertIs(passes.PilotSiteAccessPassStore,
                      passes.PilotSiteAccessPassRegistry)
        self.assertIs(passes.SiteAccessPassStore,
                      passes.PilotSiteAccessPassRegistry)
        self.assertIs(passes.AccessPassError, passes.SiteAccessPassError)
        self.assertEqual(
            passes.SiteAccessPassValidationError.status, 422)
        self.assertEqual(
            passes.SiteAccessPassSecretError.code,
            'site_access_pass_secret_error')
        self.assertEqual(
            passes.SiteAccessPassPIIError.code,
            'site_access_pass_pii_error')
        self.assertEqual(
            passes.SiteAccessPassStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError):
                passes.PilotSiteAccessPassRegistry(
                    ':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError):
                passes.PilotSiteAccessPassRegistry(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 5001):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                passes.PilotSiteAccessPassRegistry(
                    ':memory:', max_passes_per_tenant=bad_max)
            self.assertIn('max_passes_per_tenant', str(caught.exception))

        limited = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE), max_passes_per_tenant=1,
            id_generator=DeterministicIds())
        self.addCleanup(limited.close)
        first = limited.create_pass(TENANT_A, **pass_payload())
        self.assertEqual(first['pass_id'], 'sap_' + '0' * 24)
        with self.assertRaises(
                passes.SiteAccessPassLimitError) as caught:
            limited.create_pass(TENANT_A, **pass_payload(
                site_label='Synthetic Site Limit B'))
        self.assertEqual(
            str(caught.exception),
            'Site access pass limit reached for this tenant')
        other = limited.create_pass(
            TENANT_B, **pass_payload(site_label='Synthetic Site Limit C'))
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_history(TENANT_A)), 1)
        self.assertFalse(hasattr(limited, 'delete_pass'))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        passes.SiteAccessPassStorageError) as caught:
                    passes.PilotSiteAccessPassRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Site access pass registry storage unavailable')

        with passes.PilotSiteAccessPassRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds()) as store:
            created = store.create_pass(TENANT_A, **pass_payload())
            self.assertEqual(created['pass_id'], 'sap_' + '0' * 24)
            self.assertEqual(store.get_pass(
                TENANT_A, created['pass_id']), created)
            self.assertEqual(store.get_pass(
                TENANT_B, created['pass_id']), None)
        store.close()
        store.close()
        with self.assertRaises(
                passes.SiteAccessPassStorageError) as caught:
            store.list_passes(TENANT_A)
        self.assertEqual(
            str(caught.exception),
            'Site access pass registry storage unavailable')

        bad_output = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        self.addCleanup(bad_output.close)
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            bad_output.create_pass(TENANT_A, **pass_payload())
        self.assertEqual(
            str(caught.exception),
            'Site access pass id generator is invalid')
        self.assertEqual(bad_output.list_passes(TENANT_A)['items'], [])
        self.assertEqual(bad_output.list_history(TENANT_A), [])

        def raising_generator(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        raising = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=raising_generator)
        self.addCleanup(raising.close)
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            raising.create_pass(TENANT_A, **pass_payload())
        self.assertEqual(
            str(caught.exception),
            'Site access pass id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_passes(TENANT_A)['items'], [])


class CreateValidationTests(unittest.TestCase):
    def test_create_validation_labels_pii_secrets_windows_extra_fields(self):
        store = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)
        first = store.create_pass(TENANT_A, **pass_payload())
        self.assertEqual(first['pass_id'], 'sap_' + '0' * 24)
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['site_label'], 'Synthetic Site A')
        self.assertEqual(first['holder_role_label'],
                         'synthetic-role-driver')
        self.assertEqual(first['pass_type_label'],
                         'Synthetic Access Type A')
        self.assertEqual(first['valid_from'], iso(BASE))
        self.assertEqual(first['valid_to'], iso(BASE + 8 * HOUR))
        self.assertEqual(first['status'], 'issued')
        self.assertIs(first['is_issued'], True)
        self.assertIs(first['is_active'], False)
        self.assertIs(first['is_suspended'], False)
        self.assertIs(first['is_expired'], False)
        self.assertIs(first['is_revoked'], False)
        self.assertIs(first['is_within_validity'], True)
        self.assertIs(first['is_not_yet_valid'], False)
        self.assertIs(first['is_usable'], False)
        self.assertIs(first['is_checked_in'], False)
        self.assertIsNone(first['last_entry_at'])
        self.assertEqual(first['evaluated_at'], iso(BASE))
        self.assertEqual(first['created_at'], iso(BASE))
        self.assertEqual(first['updated_at'], iso(BASE))
        self.assertEqual(first['status_changed_at'], iso(BASE))
        self.assertEqual(first['created_by'], 'system')
        self.assertEqual(first['revision'], 1)
        self.assertIsNone(first['activated_at'])
        self.assertIsNone(first['suspended_at'])
        self.assertIsNone(first['revoked_at'])
        self.assertIs(first['caller_supplied_only'], True)
        self.assertIs(first['real_identity_verified'], False)
        self.assertEqual(first['label_only_notice'],
                         passes.LABEL_ONLY_NOTICE)
        self.assertEqual(first['external_calls'], 0)

        plus8 = timezone(timedelta(hours=8))
        aware = store.create_pass(
            TENANT_A, **pass_payload(
                site_label='  Synthetic   Site B  ',
                holder_role_label='Synthetic-Role-Visitor',
                pass_type_label='Synthetic Access Type B',
                valid_from=(BASE + HOUR).astimezone(plus8),
                valid_to='2026-12-22T12:00:00+08:00',
                actor='  ops  '))
        self.assertEqual(aware['site_label'], 'Synthetic   Site B')
        self.assertEqual(aware['holder_role_label'],
                         'Synthetic-Role-Visitor')
        self.assertEqual(aware['valid_from'], iso(BASE + HOUR))
        self.assertEqual(aware['valid_to'], iso(BASE + 4 * HOUR))
        self.assertEqual(aware['created_by'], 'ops')
        epoch = store.create_pass(
            TENANT_A, **pass_payload(
                site_label='Synthetic Site Epoch',
                valid_from=(BASE + 2 * HOUR).timestamp(),
                valid_to='2026-12-22T10:00:00Z'))
        self.assertEqual(epoch['valid_from'], iso(BASE + 2 * HOUR))
        self.assertEqual(epoch['valid_to'], iso(BASE + 10 * HOUR))

        entries_before = store.list_passes(TENANT_A, limit=500)['items']
        history_before = store.list_history(TENANT_A, limit=500)

        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 'x\n', 't' * 201, ['tenant']):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.create_pass(bad_tenant, **pass_payload(
                    site_label='Synthetic Bad Tenant'))
            self.assertEqual(
                str(caught.exception), 'A valid tenant_id is required')

        for field, label in (
                ('site_label', 'site_label'),
                ('holder_role_label', 'holder_role_label'),
                ('pass_type_label', 'pass_type_label')):
            for bad_label in (None, 123, '', '   ', 'bad\nlabel',
                              'bad\x00label', '\ud800', 'x' * 161):
                payload = pass_payload(site_label='Synthetic Bad Label')
                payload[field] = bad_label
                with self.assertRaises(
                        passes.SiteAccessPassValidationError) as caught:
                    store.create_pass(TENANT_A, **payload)
                message = str(caught.exception)
                self.assertTrue(message.startswith(label), message)
                self.assertNotIn(SECRET_MARKER, message)
            for secret_label in (
                    'token=' + SECRET_MARKER, 'Bearer SYNTHETICTOKEN',
                    'sk-' + 'a' * 12, 'password: ' + SECRET_MARKER):
                payload = pass_payload(site_label='Synthetic Secret Label')
                payload[field] = secret_label
                with self.assertRaises(
                        passes.SiteAccessPassSecretError) as caught:
                    store.create_pass(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    label + ' must not contain secret-like values')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            for pii_label in (
                    PII_MARKER, '+61 400 123 456', '123456789',
                    'employee 987654321'):
                payload = pass_payload(site_label='Synthetic PII Label')
                payload[field] = pii_label
                with self.assertRaises(
                        passes.SiteAccessPassPIIError) as caught:
                    store.create_pass(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    label + ' must not contain personal data')
                self.assertNotIn('987654321', str(caught.exception))
                self.assertNotIn(PII_MARKER, str(caught.exception))

        for field in ('valid_from', 'valid_to'):
            for bad_time in (None, True, False, [], {}, 'bad', '1000',
                             '2026-12-22T00:00:00',
                             datetime(2026, 12, 22), math.nan, math.inf,
                             -math.inf, SECRET_MARKER):
                with self.assertRaises(
                        passes.SiteAccessPassValidationError) as caught:
                    store.create_pass(TENANT_A, **pass_payload(
                        site_label='Synthetic Bad Time',
                        **{field: bad_time}))
                self.assertEqual(
                    str(caught.exception),
                    field + ' must be a timezone-aware timestamp')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for end in (BASE, BASE - SECOND, BASE - HOUR):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.create_pass(TENANT_A, **pass_payload(
                    site_label='Synthetic Bad Window',
                    valid_from=BASE, valid_to=end))
            self.assertEqual(
                str(caught.exception),
                'valid_to must be after valid_from')

        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.create_pass(TENANT_A, **pass_payload(
                    site_label='Synthetic Bad Actor', actor=bad_actor))
            self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = store.create_pass(
            TENANT_A, **pass_payload(
                site_label='Synthetic Redacted Actor',
                actor='token=' + SECRET_MARKER))
        self.assertEqual(redacted['created_by'], passes.REDACTED)
        self.assertEqual(store.list_history(TENANT_A, limit=500)[-1]['actor'],
                         passes.REDACTED)

        for bad_id in ('', 'sap_', 'sap_123', 'SAP_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'sap_' + 'G' * 24,
                       'sap_' + 'a' * 25, 123, [], '\ud800'):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.create_pass(TENANT_A, **pass_payload(
                    site_label='Synthetic Bad Pass Id'), pass_id=bad_id)
            self.assertEqual(str(caught.exception), 'pass_id is invalid')

        for extra in (
                {'holder_name': PII_MARKER},
                {'email': PII_MARKER},
                {'phone': '+61 400 123 456'},
                {'address': 'Synthetic Address'},
                {'employee_id': 'SYNTH-EMP-1'},
                {'person_label': 'Synthetic Person'},
                {'licence_number': 'SYNTH-LIC-1'},
                {'national_id': 'SYNTH-ID-1'},
                {'authority': SECRET_MARKER},
                {'price': 10}, {'cost': 10}, {'currency': 'AUD'},
                {'customer': SECRET_MARKER}, {'contact': 'Synthetic'},
                {'token': SECRET_MARKER}, {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.create_pass(TENANT_A, **pass_payload(
                    site_label='Synthetic Extra Field', **extra))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(PII_MARKER, str(caught.exception))

        # Validate snapshot after the redacted entry; failed calls below leave
        # entries/history unchanged.
        entries_before = store.list_passes(TENANT_A, limit=500)['items']
        history_before = store.list_history(TENANT_A, limit=500)
        explicit = store.create_pass(
            TENANT_A, **pass_payload(
                site_label='Synthetic Explicit One'), pass_id=SAP_A)
        self.assertEqual(explicit['pass_id'], SAP_A)
        with self.assertRaises(
                passes.SiteAccessPassConflictError) as caught:
            store.create_pass(
                TENANT_A, **pass_payload(
                    site_label='Synthetic Explicit Two'), pass_id=SAP_A)
        self.assertEqual(
            str(caught.exception), 'Site access pass already exists')
        tenant_b = store.create_pass(
            TENANT_B, **pass_payload(
                site_label='Synthetic Explicit One'), pass_id=SAP_A)
        self.assertEqual(tenant_b['pass_id'], SAP_A)
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(
            store.list_passes(TENANT_B)['items'], [tenant_b])
        self.assertEqual(store.get_pass(TENANT_A, SAP_A), explicit)
        same_labels = store.create_pass(
            TENANT_A, **pass_payload(
                valid_from=BASE + HOUR, valid_to=BASE + 2 * HOUR))
        self.assertNotEqual(same_labels['pass_id'], first['pass_id'])
        self.assertEqual(same_labels['site_label'], first['site_label'])
        self.assertNotIn(SECRET_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))


class LifecycleTests(unittest.TestCase):
    def test_status_lifecycle_expiry_boundaries_idempotency_and_errors(self):
        clock = FakeClock(BASE)
        store = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        one = store.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Lifecycle One',
            valid_from=BASE, valid_to=BASE + 8 * HOUR))
        created = store.list_history(TENANT_A, one['pass_id'], limit=500)
        self.assertEqual([row['action'] for row in created], ['created'])

        clock.value = BASE + 10 * MINUTE
        active = store.activate_pass(TENANT_A, one['pass_id'])
        self.assertEqual(active['status'], 'active')
        self.assertIs(active['is_active'], True)
        self.assertIs(active['is_usable'], True)
        self.assertEqual(active['revision'], 2)
        self.assertEqual(active['activated_at'], iso(BASE + 10 * MINUTE))
        self.assertEqual(active['updated_at'], iso(BASE + 10 * MINUTE))
        self.assertEqual(active['status_changed_at'],
                         iso(BASE + 10 * MINUTE))
        self.assertIsNone(active['suspended_at'])
        self.assertIsNone(active['revoked_at'])
        history = store.list_history(TENANT_A, one['pass_id'], limit=500)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed'])
        self.assertEqual(history[1]['detail'], {
            'from_status': 'issued',
            'to_status': 'active',
            'revision': 2,
        })

        clock.value = BASE + 15 * MINUTE
        history_before = store.list_history(TENANT_A, limit=500)
        noop = store.activate_pass(TENANT_A, one['pass_id'])
        self.assertEqual(noop['status'], 'active')
        self.assertEqual(noop['revision'], 2)
        self.assertEqual(noop['activated_at'], iso(BASE + 10 * MINUTE))
        self.assertEqual(noop['updated_at'], iso(BASE + 10 * MINUTE))
        self.assertEqual(noop['evaluated_at'], iso(BASE + 15 * MINUTE))
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)

        clock.value = BASE + 20 * MINUTE
        suspended = store.suspend_pass(TENANT_A, one['pass_id'])
        self.assertEqual(suspended['status'], 'suspended')
        self.assertIs(suspended['is_suspended'], True)
        self.assertIs(suspended['is_active'], False)
        self.assertIs(suspended['is_usable'], False)
        self.assertEqual(suspended['revision'], 3)
        self.assertEqual(suspended['suspended_at'], iso(BASE + 20 * MINUTE))
        self.assertEqual(suspended['activated_at'], iso(BASE + 10 * MINUTE))
        noop_suspended = store.suspend_pass(TENANT_A, one['pass_id'])
        self.assertEqual(noop_suspended['revision'], 3)
        self.assertEqual(noop_suspended['suspended_at'],
                         iso(BASE + 20 * MINUTE))

        clock.value = BASE + 30 * MINUTE
        reactivated = store.activate_pass(TENANT_A, one['pass_id'])
        self.assertEqual(reactivated['status'], 'active')
        self.assertEqual(reactivated['revision'], 4)
        self.assertEqual(reactivated['activated_at'],
                         iso(BASE + 30 * MINUTE))
        self.assertEqual(reactivated['suspended_at'], iso(BASE + 20 * MINUTE))
        self.assertIsNone(reactivated['revoked_at'])

        clock.value = BASE + 40 * MINUTE
        revoked = store.revoke_pass(TENANT_A, one['pass_id'])
        self.assertEqual(revoked['status'], 'revoked')
        self.assertIs(revoked['is_revoked'], True)
        self.assertIs(revoked['is_usable'], False)
        self.assertEqual(revoked['revision'], 5)
        self.assertEqual(revoked['revoked_at'], iso(BASE + 40 * MINUTE))
        history_revoked = store.list_history(TENANT_A, limit=500)
        self.assertEqual(
            [row['action'] for row in history_revoked],
            ['created', 'status_changed', 'status_changed',
             'status_changed', 'status_changed'])
        self.assertEqual(
            [row['detail']['to_status']
             for row in history_revoked if row['action'] == 'status_changed'],
            ['active', 'suspended', 'active', 'revoked'])
        noop_revoked = store.set_status(
            TENANT_A, one['pass_id'], 'revoked')
        self.assertEqual(noop_revoked['status'], 'revoked')
        self.assertEqual(noop_revoked['revision'], 5)
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_revoked)
        for target in ('active', 'suspended'):
            with self.assertRaises(
                    passes.SiteAccessPassStateError) as caught:
                store.set_status(TENANT_A, one['pass_id'], target)
            self.assertEqual(
                str(caught.exception),
                'Revoked access pass cannot change status')
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_revoked)

        clock.value = BASE
        two = store.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Lifecycle Two'))
        with self.assertRaises(
                passes.SiteAccessPassStateError) as caught:
            store.suspend_pass(TENANT_A, two['pass_id'])
        self.assertEqual(
            str(caught.exception),
            'Invalid access pass status transition from issued to suspended')
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.set_status(TENANT_A, two['pass_id'], 'expired')
        self.assertEqual(
            str(caught.exception),
            'Expired status is derived from valid_to')
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.set_status(TENANT_A, two['pass_id'], 'deleted')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: issued, active, suspended, revoked')
        noop_issued = store.set_status(TENANT_A, two['pass_id'], 'issued')
        self.assertEqual(noop_issued['revision'], 1)
        self.assertEqual(len(store.list_history(
            TENANT_A, two['pass_id'])), 1)
        clock.value = BASE + SECOND
        direct_revoked = store.revoke_pass(TENANT_A, two['pass_id'])
        self.assertEqual(direct_revoked['status'], 'revoked')
        self.assertEqual(direct_revoked['revision'], 2)
        self.assertEqual(direct_revoked['revoked_at'], iso(BASE + SECOND))

        # Exact validity boundary: valid_to is still active; one microsecond
        # later computed expired and terminal for status changes.
        clock.value = BASE
        third = store.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Boundary Expiry',
            valid_from=BASE, valid_to=BASE + HOUR))
        store.activate_pass(TENANT_A, third['pass_id'])
        clock.value = BASE + HOUR
        at_boundary = store.get_pass(TENANT_A, third['pass_id'])
        self.assertEqual(at_boundary['status'], 'active')
        self.assertIs(at_boundary['is_expired'], False)
        self.assertIs(at_boundary['is_within_validity'], True)
        self.assertIs(at_boundary['is_usable'], True)
        clock.value = BASE + HOUR + MICRO
        just_past = store.get_pass(TENANT_A, third['pass_id'])
        self.assertEqual(just_past['status'], 'expired')
        self.assertIs(just_past['is_expired'], True)
        self.assertIs(just_past['is_active'], False)
        self.assertIs(just_past['is_usable'], False)
        self.assertIs(just_past['is_within_validity'], False)
        history_before = store.list_history(TENANT_A, limit=500)
        for target in ('issued', 'active', 'suspended', 'revoked'):
            with self.assertRaises(
                    passes.SiteAccessPassStateError) as caught:
                store.set_status(TENANT_A, third['pass_id'], target)
            self.assertEqual(
                str(caught.exception),
                'Expired access pass cannot change status')
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)

        clock.value = BASE + 2 * HOUR
        suspended_past = store.create_pass(
            TENANT_A, **pass_payload(
                site_label='Synthetic Suspended Past Expiry',
                valid_from=BASE, valid_to=BASE + HOUR))
        # Newly created pass has valid_to in the past relative to clock; it is
        # already computed expired and cannot be activated.
        self.assertEqual(suspended_past['status'], 'expired')
        with self.assertRaises(
                passes.SiteAccessPassStateError) as caught:
            store.activate_pass(TENANT_A, suspended_past['pass_id'])
        self.assertEqual(
            str(caught.exception),
            'Expired access pass cannot change status')

        clock.value = BASE
        fourth = store.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Revoked Past Expiry',
            valid_from=BASE, valid_to=BASE + HOUR))
        store.revoke_pass(TENANT_A, fourth['pass_id'])
        clock.value = BASE + 5 * HOUR
        revoked_later = store.get_pass(TENANT_A, fourth['pass_id'])
        self.assertEqual(revoked_later['status'], 'revoked')
        self.assertIs(revoked_later['is_revoked'], True)
        self.assertIs(revoked_later['is_expired'], False)

        clock.value = BASE
        fifth = store.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Suspended Then Expired',
            valid_from=BASE, valid_to=BASE + HOUR))
        store.activate_pass(TENANT_A, fifth['pass_id'])
        clock.value = BASE + 20 * MINUTE
        store.suspend_pass(TENANT_A, fifth['pass_id'])
        clock.value = BASE + 2 * HOUR
        self.assertEqual(store.get_pass(
            TENANT_A, fifth['pass_id'])['status'], 'expired')
        with self.assertRaises(
                passes.SiteAccessPassStateError) as caught:
            store.activate_pass(TENANT_A, fifth['pass_id'])
        self.assertEqual(
            str(caught.exception),
            'Expired access pass cannot change status')

        clock.value = BASE + 10 * MINUTE
        plus8 = timezone(timedelta(hours=8))
        reactivated_explicit = store.create_pass(
            TENANT_A, **pass_payload(
                site_label='Synthetic Explicit At',
                valid_from=BASE, valid_to=BASE + 8 * HOUR))
        explicit_active = store.activate_pass(
            TENANT_A, reactivated_explicit['pass_id'],
            at=(BASE + 12 * MINUTE).astimezone(plus8))
        self.assertEqual(explicit_active['activated_at'],
                         iso(BASE + 12 * MINUTE))
        self.assertEqual(explicit_active['evaluated_at'],
                         iso(BASE + 12 * MINUTE))
        history_before = store.list_history(TENANT_A, limit=500)
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.activate_pass(
                TENANT_A, one['pass_id'], at=datetime(2026, 12, 22))
        self.assertEqual(
            str(caught.exception),
            'at must be a timezone-aware timestamp')
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.activate_pass(TENANT_A, fifth['pass_id'],
                                actor='bad\x00actor')
        self.assertEqual(str(caught.exception), 'actor is invalid')
        with self.assertRaises(
                passes.SiteAccessPassNotFoundError) as caught:
            store.activate_pass(TENANT_A, SAP_B)
        self.assertEqual(str(caught.exception),
                         'Site access pass not found')
        with self.assertRaises(
                passes.SiteAccessPassNotFoundError) as caught:
            store.activate_pass(TENANT_B, reactivated_explicit['pass_id'])
        self.assertEqual(str(caught.exception),
                         'Site access pass not found')
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.activate_pass(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'pass_id is invalid')
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)


class EntryExitLogTests(unittest.TestCase):
    def test_entry_exit_visits_boundaries_checked_in_and_log_queries(self):
        clock = FakeClock(BASE)
        store = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        p1 = store.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Entry Site',
            holder_role_label='synthetic-role-visitor',
            pass_type_label='Synthetic Entry Type',
            valid_from=BASE + 30 * MINUTE, valid_to=BASE + 2 * HOUR))
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_entry(TENANT_A, p1['pass_id'], at=BASE + 30 * MINUTE)
        self.assertEqual(
            str(caught.exception),
            'Access pass must be active to record entry')
        active = store.activate_pass(TENANT_A, p1['pass_id'], at=BASE)
        self.assertEqual(active['revision'], 2)
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_entry(TENANT_A, p1['pass_id'], at=BASE + 20 * MINUTE)
        self.assertEqual(
            str(caught.exception), 'Access pass is not valid yet')
        entered = store.record_entry(
            TENANT_A, p1['pass_id'], at=BASE + 30 * MINUTE, actor='ops')
        self.assertIs(entered['is_checked_in'], True)
        self.assertEqual(entered['last_entry_at'], iso(BASE + 30 * MINUTE))
        self.assertEqual(entered['revision'], 2)
        self.assertEqual(entered['status'], 'active')
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_entry(TENANT_A, p1['pass_id'], at=BASE + 40 * MINUTE)
        self.assertEqual(
            str(caught.exception),
            'Access pass already has an open entry')
        history = store.list_history(TENANT_A, p1['pass_id'], limit=500)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed', 'entry'])
        self.assertEqual(history[2]['actor'], 'ops')
        self.assertEqual(history[2]['at'], iso(BASE + 30 * MINUTE))
        self.assertEqual(history[2]['detail'], {
            'site_label': 'Synthetic Entry Site',
            'holder_role_label': 'synthetic-role-visitor',
            'pass_type_label': 'Synthetic Entry Type',
            'valid_from': iso(BASE + 30 * MINUTE),
            'valid_to': iso(BASE + 2 * HOUR),
        })
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_exit(TENANT_A, p1['pass_id'], at=BASE + 20 * MINUTE)
        self.assertEqual(
            str(caught.exception),
            'Exit timestamp must not precede the open entry')
        exited = store.record_exit(
            TENANT_A, p1['pass_id'], at=BASE + 30 * MINUTE, actor='ops')
        self.assertIs(exited['is_checked_in'], False)
        self.assertIsNone(exited['last_entry_at'])
        self.assertEqual(exited['revision'], 2)
        history = store.list_history(TENANT_A, p1['pass_id'], limit=500)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed', 'entry', 'exit'])
        self.assertEqual(history[3]['detail'], {
            'entry_at': iso(BASE + 30 * MINUTE),
            'site_label': 'Synthetic Entry Site',
            'holder_role_label': 'synthetic-role-visitor',
            'pass_type_label': 'Synthetic Entry Type',
        })
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_exit(TENANT_A, p1['pass_id'], at=BASE + 35 * MINUTE)
        self.assertEqual(
            str(caught.exception), 'Access pass has no open entry')

        # Re-entry, suspend while checked in, exit still allowed, then
        # activate and let the pass expire while checked in; exit closes it.
        store.record_entry(TENANT_A, p1['pass_id'], at=BASE + 45 * MINUTE)
        suspended = store.suspend_pass(
            TENANT_A, p1['pass_id'], at=BASE + 50 * MINUTE)
        self.assertEqual(suspended['status'], 'suspended')
        self.assertIs(suspended['is_checked_in'], True)
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_entry(TENANT_A, p1['pass_id'], at=BASE + 52 * MINUTE)
        self.assertEqual(
            str(caught.exception),
            'Access pass must be active to record entry')
        store.record_exit(TENANT_A, p1['pass_id'], at=BASE + 55 * MINUTE)
        store.activate_pass(TENANT_A, p1['pass_id'], at=BASE + HOUR)
        entered_late = store.record_entry(
            TENANT_A, p1['pass_id'], at=BASE + HOUR + 50 * MINUTE)
        self.assertIs(entered_late['is_checked_in'], True)
        expired_open = store.get_pass(
            TENANT_A, p1['pass_id'], at=BASE + 2 * HOUR + MICRO)
        self.assertEqual(expired_open['status'], 'expired')
        self.assertIs(expired_open['is_checked_in'], True)
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_entry(
                TENANT_A, p1['pass_id'], at=BASE + 2 * HOUR + MICRO)
        # An open entry exists only after exit closes it; entry on expired
        # pass fails regardless because expired is checked first.
        self.assertEqual(
            str(caught.exception),
            'Expired access pass cannot record entry')
        exited_expired = store.record_exit(
            TENANT_A, p1['pass_id'], at=BASE + 2 * HOUR + 10 * MINUTE)
        self.assertIs(exited_expired['is_checked_in'], False)
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_entry(
                TENANT_A, p1['pass_id'], at=BASE + 2 * HOUR + 11 * MINUTE)
        self.assertEqual(
            str(caught.exception),
            'Expired access pass cannot record entry')

        # Revoke while an entry is open; exit still closes it. Entry at
        # exact valid_to is allowed on a separate active pass.
        clock.value = BASE
        p2 = store.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Revoke Open Site',
            valid_from=BASE, valid_to=BASE + 3 * HOUR))
        store.activate_pass(TENANT_A, p2['pass_id'], at=BASE)
        store.record_entry(TENANT_A, p2['pass_id'], at=BASE + 2 * HOUR)
        revoked_open = store.revoke_pass(
            TENANT_A, p2['pass_id'], at=BASE + 2 * HOUR + MINUTE)
        self.assertEqual(revoked_open['status'], 'revoked')
        self.assertIs(revoked_open['is_checked_in'], True)
        closed_after_revoke = store.record_exit(
            TENANT_A, p2['pass_id'], at=BASE + 3 * HOUR + 2 * MINUTE)
        self.assertIs(closed_after_revoke['is_checked_in'], False)
        with self.assertRaises(passes.SiteAccessPassStateError) as caught:
            store.record_entry(
                TENANT_A, p2['pass_id'], at=BASE + 3 * HOUR + 3 * MINUTE)
        self.assertEqual(
            str(caught.exception),
            'Access pass must be active to record entry')

        clock.value = BASE
        p3 = store.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Boundary Entry Site',
            valid_from=BASE, valid_to=BASE + 3 * HOUR))
        store.activate_pass(TENANT_A, p3['pass_id'], at=BASE)
        boundary_entry = store.record_entry(
            TENANT_A, p3['pass_id'], at=BASE + 3 * HOUR)
        self.assertIs(boundary_entry['is_checked_in'], True)
        boundary_exit = store.record_exit(
            TENANT_A, p3['pass_id'], at=BASE + 3 * HOUR + SECOND)
        self.assertIs(boundary_exit['is_checked_in'], False)

        # Entry/exit log filters, aliases, pagination and tenant isolation.
        log_a = store.list_entry_exit_events(
            TENANT_A, limit=500)
        self.assertTrue(all(row['action'] in ('entry', 'exit')
                            for row in log_a))
        self.assertEqual([row['action'] for row in log_a], [
            'entry', 'exit', 'entry', 'exit', 'entry', 'exit',
            'entry', 'exit', 'entry', 'exit'])
        self.assertEqual([row['pass_id'] for row in log_a[:6]],
                         [p1['pass_id']] * 6)
        self.assertEqual([row['pass_id'] for row in log_a[6:8]],
                         [p2['pass_id']] * 2)
        self.assertEqual([row['pass_id'] for row in log_a[8:]],
                         [p3['pass_id']] * 2)
        self.assertEqual(store.entry_exit_log(TENANT_A, limit=500), log_a)
        self.assertEqual(store.list_entry_exit_log(TENANT_A, limit=500),
                         log_a)
        self.assertEqual(store.list_access_log(TENANT_A, limit=500), log_a)
        entries_only = store.list_entry_exit_events(
            TENANT_A, event='entry', limit=500)
        self.assertEqual([row['action'] for row in entries_only],
                         ['entry'] * 5)
        exits_only = store.list_entry_exit_events(
            TENANT_A, event='exit', limit=500)
        self.assertEqual([row['action'] for row in exits_only],
                         ['exit'] * 5)
        p1_log = store.list_entry_exit_events(
            TENANT_A, p1['pass_id'], limit=500)
        self.assertEqual(len(p1_log), 6)
        for offset in range(len(log_a) + 2):
            page = store.list_entry_exit_events(
                TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, log_a[offset:offset + 2])
        self.assertEqual(store.list_entry_exit_events(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_entry_exit_events(TENANT_B), [])
        self.assertEqual(store.list_history(
            TENANT_A, action='entry', limit=500), entries_only)
        self.assertEqual(store.list_history(
            TENANT_A, action='exit', limit=500), exits_only)
        for bad_event in ('created', 'status_changed', 'other', None, 1):
            if bad_event is None:
                continue
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.list_entry_exit_events(TENANT_A, event=bad_event)
            self.assertEqual(
                str(caught.exception),
                'event must be one of: entry, exit')
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.list_history(TENANT_A, action='deleted')
        self.assertEqual(
            str(caught.exception),
            'action must be one of: created, status_changed, entry, exit')
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.list_entry_exit_events(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'pass_id is invalid')
        for bad_limit in (0, 501, True, '2'):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.list_entry_exit_events(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        with self.assertRaises(passes.SiteAccessPassNotFoundError) as caught:
            store.record_entry(TENANT_A, SAP_B)
        self.assertEqual(str(caught.exception),
                         'Site access pass not found')
        with self.assertRaises(passes.SiteAccessPassNotFoundError) as caught:
            store.record_exit(TENANT_A, SAP_B)
        self.assertEqual(str(caught.exception),
                         'Site access pass not found')
        with self.assertRaises(passes.SiteAccessPassValidationError) as caught:
            store.record_entry(TENANT_A, p2['pass_id'],
                               at=datetime(2026, 12, 22))
        self.assertEqual(str(caught.exception),
                         'at must be a timezone-aware timestamp')
        with self.assertRaises(passes.SiteAccessPassValidationError) as caught:
            store.record_exit(TENANT_A, p2['pass_id'],
                              at=datetime(2026, 12, 22))
        self.assertEqual(str(caught.exception),
                         'at must be a timezone-aware timestamp')


class ListingIsolationSummaryTests(unittest.TestCase):
    def test_list_filters_pagination_summary_tenant_isolation_history(self):
        clock = FakeClock(BASE)
        store = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        specs = (
            ('Synthetic Site A', 'role-alpha', 'type-one',
             BASE, BASE + 2 * HOUR),
            ('Synthetic Site A', 'role-beta', 'type-two',
             BASE, BASE + 2 * HOUR),
            ('Synthetic Site B', 'role-alpha', 'type-one',
             BASE, BASE + 2 * HOUR),
            ('Synthetic Site B', 'role-beta', 'type-two',
             BASE, BASE + 30 * MINUTE),
            ('Synthetic Site A', 'role-alpha', 'type-two',
             BASE, BASE + 4 * HOUR),
        )
        ids = []
        for index, (site, role, ptype, vfrom, vto) in enumerate(specs):
            clock.value = BASE + index * SECOND
            item = store.create_pass(
                TENANT_A, site_label=site, holder_role_label=role,
                pass_type_label=ptype, valid_from=vfrom, valid_to=vto)
            ids.append(item['pass_id'])
        clock.value = BASE + 5 * SECOND
        tenant_b = store.create_pass(
            TENANT_B, **pass_payload(
                site_label='Synthetic Site Tenant B'), pass_id=SAP_A)
        self.assertEqual(tenant_b['pass_id'], SAP_A)

        clock.value = BASE + 10 * MINUTE
        store.activate_pass(TENANT_A, ids[0])
        store.activate_pass(TENANT_A, ids[2])
        store.activate_pass(TENANT_A, ids[3])
        store.activate_pass(TENANT_A, ids[4])
        store.suspend_pass(TENANT_A, ids[4])
        store.record_entry(TENANT_A, ids[0], actor='ops')
        eval_at = BASE + HOUR
        clock.value = eval_at

        listed = store.list_passes(TENANT_A, limit=500)
        self.assertEqual(listed['count'], 5)
        self.assertEqual(listed['evaluated_at'], iso(eval_at))
        self.assertEqual(
            [item['pass_id'] for item in listed['items']],
            [ids[4], ids[3], ids[2], ids[1], ids[0]])
        by_id = {item['pass_id']: item for item in listed['items']}
        self.assertEqual(by_id[ids[0]]['status'], 'active')
        self.assertIs(by_id[ids[0]]['is_usable'], True)
        self.assertIs(by_id[ids[0]]['is_checked_in'], True)
        self.assertEqual(by_id[ids[0]]['last_entry_at'],
                         iso(BASE + 10 * MINUTE))
        self.assertEqual(by_id[ids[1]]['status'], 'issued')
        self.assertEqual(by_id[ids[2]]['status'], 'active')
        self.assertEqual(by_id[ids[3]]['status'], 'expired')
        self.assertIs(by_id[ids[3]]['is_expired'], True)
        self.assertEqual(by_id[ids[4]]['status'], 'suspended')
        self.assertIs(by_id[ids[2]]['is_checked_in'], False)
        self.assertEqual(
            [item['created_at'] for item in listed['items']],
            [iso(BASE + index * SECOND) for index in (4, 3, 2, 1, 0)])

        self.assertEqual(
            store.list_passes(
                TENANT_B, at=BASE + 5 * SECOND)['items'], [tenant_b])
        self.assertEqual(store.get_pass(TENANT_A, ids[0]), by_id[ids[0]])
        self.assertIsNone(store.get_pass(TENANT_A, SAP_A))
        self.assertEqual(
            store.get_pass(TENANT_B, SAP_A, at=BASE + 5 * SECOND), tenant_b)
        self.assertIsNone(store.get_pass(TENANT_C, ids[0]))
        self.assertEqual(store.list_passes(TENANT_C)['items'], [])

        def listed_ids(**kwargs):
            page = store.list_passes(TENANT_A, limit=500, **kwargs)
            return [item['pass_id'] for item in page['items']]

        self.assertEqual(listed_ids(status='active'), [ids[2], ids[0]])
        self.assertEqual(listed_ids(status='issued'), [ids[1]])
        self.assertEqual(listed_ids(status='suspended'), [ids[4]])
        self.assertEqual(listed_ids(status='expired'), [ids[3]])
        self.assertEqual(listed_ids(status='revoked'), [])
        self.assertEqual(listed_ids(site_label='  SYNTHETIC   SITE A  '),
                         [ids[4], ids[1], ids[0]])
        self.assertEqual(listed_ids(holder_role_label='ROLE-ALPHA'),
                         [ids[4], ids[2], ids[0]])
        self.assertEqual(listed_ids(pass_type_label='TYPE-ONE'),
                         [ids[2], ids[0]])
        self.assertEqual(listed_ids(site_label='Synthetic Site A',
                                    status='active'), [ids[0]])
        self.assertEqual(listed_ids(holder_role_label='role-beta',
                                    status='expired'), [ids[3]])
        self.assertEqual(listed_ids(site_label='Synthetic Site B',
                                    pass_type_label='type-one'), [ids[2]])

        full = [ids[4], ids[3], ids[2], ids[1], ids[0]]
        for offset in range(len(full) + 2):
            page = store.list_passes(TENANT_A, limit=1, offset=offset,
                                     at=eval_at)
            self.assertEqual(page['count'], len(page['items']))
            self.assertEqual([item['pass_id'] for item in page['items']],
                             full[offset:offset + 1])
        page_two = store.list_passes(TENANT_A, limit=2, offset=1, at=eval_at)
        self.assertEqual([item['pass_id'] for item in page_two['items']],
                         [ids[3], ids[2]])
        self.assertEqual(store.list_passes(
            TENANT_A, limit=500, offset=100000),
            {'items': [], 'count': 0, 'evaluated_at': iso(eval_at)})

        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.list_passes(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.list_passes(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.list_passes(TENANT_A, status='Active')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: issued, active, suspended, expired, revoked')
        with self.assertRaises(
                passes.SiteAccessPassSecretError) as caught:
            store.list_passes(TENANT_A, site_label='token=' + SECRET_MARKER)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(passes.SiteAccessPassPIIError) as caught:
            store.list_passes(TENANT_A, holder_role_label=PII_MARKER)
        self.assertEqual(
            str(caught.exception),
            'holder_role_label must not contain personal data')
        self.assertNotIn(PII_MARKER, str(caught.exception))
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.list_passes(TENANT_A, pass_type_label='bad\nlabel')
        self.assertEqual(str(caught.exception), 'pass_type_label is invalid')

        self.assertEqual(store.status_summary(TENANT_A, at=eval_at), {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(eval_at),
            'total': 5,
            'issued': 1,
            'active': 2,
            'suspended': 1,
            'expired': 1,
            'revoked': 0,
            'checked_in': 1,
        })
        self.assertEqual(store.status_summary(TENANT_B, at=eval_at), {
            'tenant_id': TENANT_B,
            'evaluated_at': iso(eval_at),
            'total': 1,
            'issued': 1,
            'active': 0,
            'suspended': 0,
            'expired': 0,
            'revoked': 0,
            'checked_in': 0,
        })
        self.assertEqual(store.status_summary(
            TENANT_C, at=eval_at)['total'], 0)

        for bad_id in ('', 'sap_', 'sap_123', 'SAP_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'sap_' + 'G' * 24,
                       'sap_' + 'a' * 25, 123, None, []):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.get_pass(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception), 'pass_id is invalid')
        for bad_tenant in (None, '', 'bad tenant'):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.list_passes(bad_tenant)
            self.assertEqual(
                str(caught.exception), 'A valid tenant_id is required')

        history_a = store.list_history(TENANT_A, limit=500)
        self.assertEqual(len(history_a), 11)
        self.assertEqual([row['event_id'] for row in history_a],
                         sorted(row['event_id'] for row in history_a))
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in history_a))
        self.assertEqual(
            [row['action'] for row in history_a[:5]], ['created'] * 5)
        self.assertEqual([row['pass_id'] for row in history_a[:5]], ids)
        self.assertEqual(
            [row['action'] for row in history_a[5:]],
            ['status_changed', 'status_changed', 'status_changed',
             'status_changed', 'status_changed', 'entry'])
        history_b = store.list_history(TENANT_B, limit=500)
        self.assertEqual(len(history_b), 1)
        self.assertEqual(history_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(history_b[0]['pass_id'], SAP_A)
        self.assertEqual(store.list_history(TENANT_C), [])
        self.assertNotIn(SECRET_MARKER, json.dumps(
            history_a + history_b, sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            history_a + history_b, sort_keys=True))

        self.assertEqual(
            [row['action'] for row in store.list_history(
                TENANT_A, ids[3], limit=500)],
            ['created', 'status_changed'])
        self.assertEqual(
            [row['pass_id'] for row in store.list_history(
                TENANT_A, action='status_changed', limit=500)],
            [ids[0], ids[2], ids[3], ids[4], ids[4]])
        self.assertEqual(
            [row['pass_id'] for row in store.list_history(
                TENANT_A, action='entry', limit=500)],
            [ids[0]])
        self.assertEqual(
            store.list_history(TENANT_A, ids[2], action='entry'), [])
        for offset in range(len(history_a) + 2):
            page = store.list_history(TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, history_a[offset:offset + 2])
        self.assertEqual(store.list_history(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_audit(TENANT_A, limit=500), history_a)
        self.assertEqual(store.list_events(TENANT_A, limit=500), history_a)
        self.assertEqual(store.pass_history(TENANT_A, limit=500), history_a)
        entry_log = store.list_entry_exit_events(TENANT_A, limit=500)
        self.assertEqual(len(entry_log), 1)
        self.assertEqual(entry_log[0]['action'], 'entry')
        self.assertEqual(entry_log[0]['pass_id'], ids[0])
        self.assertEqual(store.list_entry_exit_events(
            TENANT_A, event='exit'), [])
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            store.list_history(TENANT_A, action='deleted')
        self.assertEqual(
            str(caught.exception),
            'action must be one of: created, status_changed, entry, exit')
        self.assertEqual(store.list_history(TENANT_A, limit=500), history_a)
        self.assertEqual(len(store.list_passes(
            TENANT_A, limit=500)['items']), 5)


class PersistenceConcurrencyHygieneTests(unittest.TestCase):
    def test_persistence_reopen_schema_raw_bytes_no_delete_triggers_closed(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-access-passes' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = passes.PilotSiteAccessPassRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            first = store.create_pass(
                TENANT_A, **pass_payload(
                    site_label='Synthetic Persisted One',
                    actor='token=' + SECRET_MARKER))
            self.assertEqual(first['created_by'], passes.REDACTED)
            second = store.create_pass(
                TENANT_A, **pass_payload(
                    site_label='Synthetic Persisted Two',
                    holder_role_label='synthetic-role-escort',
                    pass_type_label='Synthetic Type Two',
                    actor='ops'))
            clock.value = BASE + 10 * MINUTE
            active = store.activate_pass(
                TENANT_A, second['pass_id'], actor='ops')
            entered = store.record_entry(
                TENANT_A, second['pass_id'], actor='ops')
            self.assertIs(entered['is_checked_in'], True)
            history_before = store.list_history(TENANT_A, limit=500)
            self.assertEqual(len(history_before), 4)
            self.assertEqual(
                [row['actor'] for row in history_before],
                [passes.REDACTED, 'ops', 'ops', 'ops'])
            self.assertNotIn(SECRET_MARKER, json.dumps(
                history_before, sort_keys=True))

            with self.assertRaises(
                    passes.SiteAccessPassSecretError) as caught:
                store.create_pass(TENANT_A, **pass_payload(
                    site_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(passes.SiteAccessPassPIIError) as caught:
                store.create_pass(TENANT_A, **pass_payload(
                    holder_role_label=PII_MARKER))
            self.assertNotIn(PII_MARKER, str(caught.exception))
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                store.create_pass(TENANT_A, **pass_payload(
                    site_label='Synthetic Rejected Extra',
                    email=PII_MARKER))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(PII_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A, limit=500),
                             history_before)

            columns = set()
            for table in (passes.PASSES_TABLE, passes.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'name', 'person', 'holder_name', 'email', 'phone',
                    'address', 'employee', 'id_number', 'national',
                    'passport', 'licence', 'license', 'biometric', 'photo',
                    'dob', 'birth', 'price', 'cost', 'currency', 'customer',
                    'contact', 'secret', 'credential', 'password', 'token',
                    'cookie', 'authorization', 'api_key', 'notes',
                    'authority', 'feed', 'invoice', 'payment'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'pass_id', 'site_label', 'site_key',
                'holder_role_label', 'holder_role_key', 'pass_type_label',
                'pass_type_key', 'valid_from', 'valid_to', 'raw_status',
                'created_at', 'created_by', 'updated_at', 'updated_by',
                'status_changed_at', 'activated_at', 'suspended_at',
                'revoked_at', 'revision', 'event_id', 'action', 'actor',
                'at', 'detail',
            })
            self.assertEqual(len(columns), 25)
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

            store.close()
            store.close()
            reopened = passes.PilotSiteAccessPassRegistry(
                path, now=lambda: BASE + 20 * MINUTE)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_pass(
                TENANT_A, first['pass_id'], at=BASE), first)
            self.assertEqual(reopened.get_pass(
                TENANT_A, second['pass_id'], at=BASE + 10 * MINUTE),
                entered)
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_before)
            self.assertEqual(reopened.status_summary(TENANT_A), {
                'tenant_id': TENANT_A,
                'evaluated_at': iso(BASE + 20 * MINUTE),
                'total': 2,
                'issued': 1,
                'active': 1,
                'suspended': 0,
                'expired': 0,
                'revoked': 0,
                'checked_in': 1,
            })
            exited = reopened.record_exit(
                TENANT_A, second['pass_id'], actor='ops')
            self.assertIs(exited['is_checked_in'], False)
            history_after = reopened.list_history(TENANT_A, limit=500)
            self.assertEqual(len(history_after), 5)
            self.assertEqual(history_after[-1]['action'], 'exit')

            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_site_access_passes'
                    ' WHERE tenant_id=? AND pass_id=?',
                    (TENANT_A, first['pass_id']))
            reopened._db.rollback()
            for column, value in (
                    ('site_label', 'Tampered Site'),
                    ('site_key', 'tampered site'),
                    ('holder_role_label', 'tampered-role'),
                    ('holder_role_key', 'tampered-role'),
                    ('pass_type_label', 'Tampered Type'),
                    ('pass_type_key', 'tampered type'),
                    ('valid_from', iso(BASE + SECOND)),
                    ('valid_to', iso(BASE + 2 * HOUR)),
                    ('created_at', iso(BASE + timedelta(days=1))),
                    ('created_by', 'mallory')):
                with self.assertRaises(sqlite3.Error):
                    reopened._db.execute(
                        'UPDATE pilot_site_access_passes SET '
                        f'{column}=?, revision=revision+1'
                        ' WHERE tenant_id=? AND pass_id=?',
                        (value, TENANT_A, first['pass_id']))
                reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_site_access_passes SET revision=1'
                    ' WHERE tenant_id=? AND pass_id=?',
                    (TENANT_A, second['pass_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_site_access_passes SET raw_status='suspended',"
                    ' revision=revision+1'
                    ' WHERE tenant_id=? AND pass_id=?',
                    (TENANT_A, first['pass_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_site_access_passes SET raw_status='issued',"
                    ' revision=revision+1'
                    ' WHERE tenant_id=? AND pass_id=?',
                    (TENANT_A, second['pass_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_site_access_pass_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_site_access_pass_events'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_after)
            self.assertEqual(reopened.get_pass(
                TENANT_A, second['pass_id']), exited)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

        closed = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        entry = closed.create_pass(TENANT_A, **pass_payload())
        closed.close()
        closed.close()
        calls = (
            lambda: closed.create_pass(TENANT_A, **pass_payload()),
            lambda: closed.get_pass(TENANT_A, entry['pass_id']),
            lambda: closed.set_status(
                TENANT_A, entry['pass_id'], 'active'),
            lambda: closed.activate_pass(TENANT_A, entry['pass_id']),
            lambda: closed.suspend_pass(TENANT_A, entry['pass_id']),
            lambda: closed.revoke_pass(TENANT_A, entry['pass_id']),
            lambda: closed.record_entry(TENANT_A, entry['pass_id']),
            lambda: closed.record_exit(TENANT_A, entry['pass_id']),
            lambda: closed.list_passes(TENANT_A),
            lambda: closed.status_summary(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.list_entry_exit_events(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(
                    passes.SiteAccessPassStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Site access pass registry storage unavailable')

    def test_concurrent_limit_entry_race_duplicate_ids_and_generator(self):
        limited = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE), max_passes_per_tenant=5)
        self.addCleanup(limited.close)

        def attempt_unique(index):
            try:
                return limited.create_pass(
                    TENANT_A, **pass_payload(
                        site_label=f'Synthetic Site Limit {index}',
                        holder_role_label=f'role-limit-{index}',
                        pass_type_label='Synthetic Type Limit'))
            except passes.SiteAccessPassLimitError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(attempt_unique, range(12)))
        succeeded = [item for item in results if isinstance(item, dict)]
        limited_errors = [item for item in results
                          if isinstance(item,
                                        passes.SiteAccessPassLimitError)]
        self.assertEqual(len(succeeded), 5)
        self.assertEqual(len(limited_errors), 7)
        self.assertTrue(all(
            str(item) == 'Site access pass limit reached for this tenant'
            for item in limited_errors))
        self.assertEqual(len(limited.list_passes(
            TENANT_A, limit=500)['items']), 5)
        self.assertEqual(len(limited.list_history(
            TENANT_A, action='created', limit=500)), 5)
        other = limited.create_pass(TENANT_B, **pass_payload())
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_passes(
            TENANT_A, limit=500)['items']), 5)

        raced = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE), max_passes_per_tenant=50)
        self.addCleanup(raced.close)
        active_pass = raced.create_pass(TENANT_A, **pass_payload())
        raced.activate_pass(TENANT_A, active_pass['pass_id'])

        def attempt_entry(index):
            try:
                return raced.record_entry(
                    TENANT_A, active_pass['pass_id'], actor=f'ops-{index}')
            except passes.SiteAccessPassStateError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            race_results = list(pool.map(attempt_entry, range(8)))
        winners = [item for item in race_results if isinstance(item, dict)]
        state_errors = [item for item in race_results
                        if isinstance(item,
                                      passes.SiteAccessPassStateError)]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(state_errors), 7)
        self.assertTrue(all(
            str(item) == 'Access pass already has an open entry'
            for item in state_errors))
        log = raced.list_entry_exit_events(TENANT_A)
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]['action'], 'entry')
        self.assertIs(raced.get_pass(
            TENANT_A, active_pass['pass_id'])['is_checked_in'], True)

        dup_store = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE), max_passes_per_tenant=50)
        self.addCleanup(dup_store.close)

        def attempt_duplicate_id(index):
            try:
                return dup_store.create_pass(
                    TENANT_A, **pass_payload(
                        site_label=f'Synthetic Duplicate Id {index}'),
                    pass_id=SAP_A)
            except passes.SiteAccessPassConflictError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            dup_results = list(pool.map(attempt_duplicate_id, range(8)))
        dup_winners = [item for item in dup_results
                       if isinstance(item, dict)]
        dup_conflicts = [item for item in dup_results
                         if isinstance(item,
                                       passes.SiteAccessPassConflictError)]
        self.assertEqual(len(dup_winners), 1)
        self.assertEqual(len(dup_conflicts), 7)
        self.assertEqual(len(dup_store.list_passes(TENANT_A)['items']), 1)
        self.assertEqual(len(dup_store.list_history(TENANT_A)), 1)

        colliding_values = iter([
            'sap_' + '0' * 23 + '1',
            'sap_' + '0' * 23 + '1',
            'sap_' + '0' * 23 + '2',
        ])

        def colliding_generator(prefix):
            self.assertEqual(prefix, 'sap_')
            return next(colliding_values)

        retry = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=colliding_generator)
        self.addCleanup(retry.close)
        retry_first = retry.create_pass(
            TENANT_A, **pass_payload(site_label='Synthetic Retry One'))
        retry_second = retry.create_pass(
            TENANT_A, **pass_payload(site_label='Synthetic Retry Two'))
        self.assertEqual(retry_first['pass_id'], 'sap_' + '0' * 23 + '1')
        self.assertEqual(retry_second['pass_id'], 'sap_' + '0' * 23 + '2')
        self.assertEqual(len(retry.list_history(TENANT_A)), 2)

        constant_id = 'sap_' + 'a' * 24
        exhausted = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: constant_id)
        self.addCleanup(exhausted.close)
        exhausted.create_pass(
            TENANT_A, **pass_payload(site_label='Synthetic Exhausted One'))
        with self.assertRaises(
                passes.SiteAccessPassStorageError) as caught:
            exhausted.create_pass(
                TENANT_A, **pass_payload(
                    site_label='Synthetic Exhausted Two'))
        self.assertEqual(
            str(caught.exception),
            'Could not allocate site access pass id')
        self.assertEqual(len(exhausted.list_passes(TENANT_A)['items']), 1)
        self.assertEqual(len(exhausted.list_history(TENANT_A)), 1)

    def test_clock_formats_explicit_at_import_schema_and_label_only_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_pass = aware.create_pass(TENANT_A, **pass_payload())
        self.assertEqual(aware_pass['created_at'], iso(BASE))
        self.assertEqual(aware.list_history(TENANT_A)[0]['at'], iso(BASE))
        epoch = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_pass(
            TENANT_A, **pass_payload())['created_at'], iso(BASE))
        iso_clock = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=lambda: '2026-12-22T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_pass(
            TENANT_A, **pass_payload())['created_at'], iso(BASE))

        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 22),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = passes.PilotSiteAccessPassRegistry(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                bad_store.create_pass(TENANT_A, **pass_payload())
            self.assertEqual(
                str(caught.exception),
                'Site access pass registry clock is invalid')
            self.assertEqual(
                bad_store.list_passes(TENANT_A, at=BASE)['items'], [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                bad_store.status_summary(TENANT_A)
            self.assertEqual(
                str(caught.exception),
                'Site access pass registry clock is invalid')

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(
                passes.SiteAccessPassValidationError) as caught:
            raising.create_pass(TENANT_A, **pass_payload())
        self.assertEqual(
            str(caught.exception),
            'Site access pass registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_history(TENANT_A), [])

        override = passes.PilotSiteAccessPassRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(override.close)
        override.create_pass(TENANT_A, **pass_payload(
            site_label='Synthetic Clock One'))
        override._now = FakeClock('bad clock value')
        moment = BASE + 5 * MINUTE
        second = override.create_pass(
            TENANT_A, **pass_payload(site_label='Synthetic Clock Two'),
            at=moment.astimezone(plus8))
        self.assertEqual(second['created_at'], iso(moment))
        self.assertEqual(second['evaluated_at'], iso(moment))
        self.assertEqual(second['valid_from'], iso(BASE))
        self.assertEqual(override.list_history(TENANT_A)[-1]['at'],
                         iso(moment))
        history_before = override.list_history(TENANT_A, limit=500)
        for bad_at in ('bad', datetime(2026, 12, 22), True, [], SECRET_MARKER,
                       '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                override.create_pass(
                    TENANT_A, **pass_payload(
                        site_label='Synthetic Bad Explicit At'), at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    passes.SiteAccessPassValidationError) as caught:
                override.activate_pass(
                    TENANT_A, second['pass_id'], at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
        self.assertEqual(override.list_history(TENANT_A, limit=500),
                         history_before)
        activated = override.activate_pass(
            TENANT_A, second['pass_id'],
            at=(moment + SECOND).astimezone(plus8))
        self.assertEqual(activated['activated_at'], iso(moment + SECOND))
        entered = override.record_entry(
            TENANT_A, second['pass_id'], at=(moment + 2 * SECOND))
        self.assertIs(entered['is_checked_in'], True)
        exited = override.record_exit(
            TENANT_A, second['pass_id'], at=(moment + 3 * SECOND))
        self.assertIs(exited['is_checked_in'], False)

        source = Path(passes.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imported.add(node.module.split('.')[0])
                else:
                    imported.add(node.module or '')
        self.assertTrue(imported <= {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
        }, imported)
        self.assertTrue(imported.isdisjoint({
            'urllib', 'requests', 'http', 'socket', 'smtplib', 'subprocess',
            'ftplib', 'ssl', 'asyncio', 'aiohttp', 'httpx', 'email', 'os',
            'shutil', 'pickle', 'marshal', 'ctypes',
        }), imported)
        for forbidden_call in (
                'urlopen', 'requests.', 'smtplib', 'subprocess', 'socket.',
                'os.system', 'os.popen', 'eval(', 'exec('):
            self.assertNotIn(forbidden_call, source)

        self.assertIn('NOT YET READY FOR PILOTS', passes.__doc__)
        self.assertIn('caller-supplied', passes.__doc__.lower())
        self.assertIn('personal', passes.__doc__.lower())
        self.assertIn("'caller_supplied_only': True", source)
        self.assertIn("'real_identity_verified': False", source)
        self.assertIn("'external_calls': 0", source)
        for payload in (aware_pass, activated, entered, exited):
            self.assertIs(payload['caller_supplied_only'], True)
            self.assertIs(payload['real_identity_verified'], False)
            self.assertEqual(payload['label_only_notice'],
                             passes.LABEL_ONLY_NOTICE)
            self.assertEqual(payload['external_calls'], 0)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [aware_pass, activated, entered, exited,
             override.list_history(TENANT_A, limit=500)], sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            [aware_pass, activated, entered, exited,
             override.list_history(TENANT_A, limit=500)], sort_keys=True))


if __name__ == '__main__':
    unittest.main()
