"""A417 deterministic synthetic tests for pilot emergency drill registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real emergency
drills, evacuation services, authorities, customers, contacts, prices,
network, email, provider, deployment, secrets or package calls. Covers
caller-supplied tenant drill labels/site/type/planned date/aggregate counts,
planned->completed/cancelled lifecycle with idempotent no-ops, list filters/
pagination, status summary, history queries, tenant isolation, immutable/
no-delete triggers, private persistence, concurrency/id collisions, clock
formats, secret/PII-free non-echoing errors, and caller-supplied honesty.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_emergency_drills as drills

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
SECRET_MARKER = 'SYNTHETIC-A417-SECRET-MARKER-67'
PII_MARKER = 'synthetic.warden@example.invalid'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
DRL_A = 'drl_' + 'a' * 24
DRL_B = 'drl_' + 'b' * 24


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


def drill_payload(**overrides):
    value = {
        'drill_label': 'Synthetic Evacuation Drill A',
        'site_label': 'Synthetic Site A',
        'drill_type_label': 'Synthetic Type Evacuation',
        'planned_date': '2027-03-15',
        'participant_count': 25,
        'duration_minutes': 45,
    }
    value.update(overrides)
    return value


class ConstructorStorageTests(unittest.TestCase):
    def test_constants_constructor_private_storage_aliases_bounds(self):
        self.assertEqual(drills.DRILLS_TABLE, 'pilot_emergency_drills')
        self.assertEqual(drills.EVENTS_TABLE,
                         'pilot_emergency_drill_events')
        self.assertEqual(drills.DRILL_ID_PREFIX, 'drl_')
        self.assertEqual(drills.DRILL_ID_PATTERN, r'^drl_[0-9a-f]{24}$')
        self.assertEqual(drills.STATUSES,
                         ('planned', 'completed', 'cancelled'))
        self.assertEqual(drills.LEGAL_TRANSITIONS, {
            'planned': ('completed', 'cancelled'),
            'completed': (),
            'cancelled': (),
        })
        self.assertEqual(drills.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(drills.MAX_PARTICIPANTS, 1000000)
        self.assertEqual(drills.MAX_DURATION_MINUTES, 10080)
        self.assertEqual(drills.DEFAULT_MAX_DRILLS_PER_TENANT, 1000)
        self.assertEqual(drills.HARD_MAX_DRILLS_PER_TENANT, 5000)
        self.assertEqual(drills.MAX_LIST_LIMIT, 500)
        self.assertEqual(drills.MAX_LIST_OFFSET, 100000)
        self.assertIn('not a real drill', drills.CALLER_SUPPLIED_NOTICE)
        self.assertIs(drills.EmergencyDrillRegistry,
                      drills.PilotEmergencyDrillRegistry)
        self.assertIs(drills.PilotEmergencyDrillStore,
                      drills.PilotEmergencyDrillRegistry)
        self.assertIs(drills.EmergencyDrillStore,
                      drills.PilotEmergencyDrillRegistry)
        self.assertEqual(drills.EmergencyDrillValidationError.status, 422)
        self.assertEqual(drills.EmergencyDrillSecretError.code,
                         'emergency_drill_secret_error')
        self.assertEqual(drills.EmergencyDrillPIIError.code,
                         'emergency_drill_pii_error')
        self.assertEqual(drills.EmergencyDrillStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(drills.EmergencyDrillValidationError):
                drills.PilotEmergencyDrillRegistry(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(drills.EmergencyDrillValidationError):
                drills.PilotEmergencyDrillRegistry(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 5001):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                drills.PilotEmergencyDrillRegistry(
                    ':memory:', max_drills_per_tenant=bad_max)
            self.assertIn('max_drills_per_tenant', str(caught.exception))

        limited = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE), max_drills_per_tenant=1,
            id_generator=DeterministicIds())
        self.addCleanup(limited.close)
        first = limited.create_drill(TENANT_A, **drill_payload())
        self.assertEqual(first['drill_id'], 'drl_' + '0' * 24)
        with self.assertRaises(drills.EmergencyDrillLimitError) as caught:
            limited.create_drill(
                TENANT_A, **drill_payload(
                    drill_label='Synthetic Evacuation Drill Limit B'))
        self.assertEqual(
            str(caught.exception),
            'Emergency drill limit reached for this tenant')
        other = limited.create_drill(
            TENANT_B, **drill_payload(
                drill_label='Synthetic Evacuation Drill Limit C'))
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_history(TENANT_A)), 1)
        self.assertFalse(hasattr(limited, 'delete_drill'))
        self.assertFalse(hasattr(limited, 'update_drill'))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        drills.EmergencyDrillStorageError) as caught:
                    drills.PilotEmergencyDrillRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Emergency drill registry storage unavailable')

        with drills.PilotEmergencyDrillRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds()) as store:
            created = store.create_drill(TENANT_A, **drill_payload())
            self.assertEqual(created['drill_id'], 'drl_' + '0' * 24)
            self.assertEqual(store.get_drill(
                TENANT_A, created['drill_id']), created)
            self.assertIsNone(store.get_drill(
                TENANT_B, created['drill_id']))
        store.close()
        store.close()
        with self.assertRaises(drills.EmergencyDrillStorageError) as caught:
            store.list_drills(TENANT_A)
        self.assertEqual(
            str(caught.exception),
            'Emergency drill registry storage unavailable')

        bad_output = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        self.addCleanup(bad_output.close)
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            bad_output.create_drill(TENANT_A, **drill_payload())
        self.assertEqual(
            str(caught.exception),
            'Emergency drill id generator is invalid')
        self.assertEqual(bad_output.list_drills(TENANT_A)['items'], [])

        def raising_generator(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        raising = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=raising_generator)
        self.addCleanup(raising.close)
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            raising.create_drill(TENANT_A, **drill_payload())
        self.assertEqual(
            str(caught.exception),
            'Emergency drill id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_drills(TENANT_A)['items'], [])


class CreateValidationTests(unittest.TestCase):
    def test_create_validation_labels_pii_secrets_date_counts_extra_redaction(self):
        store = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)
        first = store.create_drill(TENANT_A, **drill_payload())
        self.assertEqual(first['drill_id'], 'drl_' + '0' * 24)
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['drill_label'],
                         'Synthetic Evacuation Drill A')
        self.assertEqual(first['site_label'], 'Synthetic Site A')
        self.assertEqual(first['drill_type_label'],
                         'Synthetic Type Evacuation')
        self.assertEqual(first['planned_date'], '2027-03-15')
        self.assertEqual(first['participant_count'], 25)
        self.assertEqual(first['duration_minutes'], 45)
        self.assertEqual(first['status'], 'planned')
        self.assertIs(first['is_planned'], True)
        self.assertIs(first['is_completed'], False)
        self.assertIs(first['is_cancelled'], False)
        self.assertEqual(first['created_at'], iso(BASE))
        self.assertEqual(first['updated_at'], iso(BASE))
        self.assertEqual(first['status_changed_at'], iso(BASE))
        self.assertIsNone(first['completed_at'])
        self.assertIsNone(first['cancelled_at'])
        self.assertEqual(first['created_by'], 'system')
        self.assertEqual(first['updated_by'], 'system')
        self.assertEqual(first['revision'], 1)
        self.assertEqual(first['record_source'],
                         'caller_supplied_synthetic')
        self.assertIs(first['caller_supplied_only'], True)
        self.assertIs(first['real_drill_verified'], False)
        self.assertEqual(first['caller_supplied_notice'],
                         drills.CALLER_SUPPLIED_NOTICE)
        self.assertEqual(first['external_calls'], 0)
        history = store.list_history(TENANT_A, first['drill_id'], limit=500)
        self.assertEqual([row['action'] for row in history], ['created'])
        self.assertEqual(history[0]['detail'], {
            'drill_label': 'Synthetic Evacuation Drill A',
            'site_label': 'Synthetic Site A',
            'drill_type_label': 'Synthetic Type Evacuation',
            'planned_date': '2027-03-15',
            'participant_count': 25,
            'duration_minutes': 45,
            'raw_status': 'planned',
            'revision': 1,
        })

        plus8 = timezone(timedelta(hours=8))
        canonical = store.create_drill(
            TENANT_A, **drill_payload(
                drill_label='  Synthetic   Fire Drill B  ',
                site_label='Synthetic Site B',
                drill_type_label='Synthetic Type Fire',
                planned_date=date(2028, 2, 29),
                participant_count=0, duration_minutes=0, actor='  ops  ',
                at=(BASE + 5 * SECOND).astimezone(plus8)))
        self.assertEqual(canonical['drill_label'],
                         'Synthetic   Fire Drill B')
        self.assertEqual(canonical['site_label'], 'Synthetic Site B')
        self.assertEqual(canonical['drill_type_label'],
                         'Synthetic Type Fire')
        self.assertEqual(canonical['planned_date'], '2028-02-29')
        self.assertEqual(canonical['participant_count'], 0)
        self.assertEqual(canonical['duration_minutes'], 0)
        self.assertEqual(canonical['created_by'], 'ops')
        self.assertEqual(canonical['created_at'], iso(BASE + 5 * SECOND))
        max_counts = store.create_drill(
            TENANT_A, **drill_payload(
                drill_label='Synthetic Max Counts',
                participant_count=1000000, duration_minutes=10080))
        self.assertEqual(max_counts['participant_count'], 1000000)
        self.assertEqual(max_counts['duration_minutes'], 10080)

        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 'x\n', 't' * 201, ['tenant']):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.create_drill(bad_tenant, **drill_payload(
                    drill_label='Synthetic Bad Tenant'))
            self.assertEqual(
                str(caught.exception), 'A valid tenant_id is required')

        for field, label in (
                ('drill_label', 'drill_label'),
                ('site_label', 'site_label'),
                ('drill_type_label', 'drill_type_label')):
            for bad_label in (None, 123, '', '   ', 'bad\nlabel',
                              'bad\x00label', '\ud800', 'x' * 161):
                payload = drill_payload()
                payload[field] = bad_label
                with self.assertRaises(
                        drills.EmergencyDrillValidationError) as caught:
                    store.create_drill(TENANT_A, **payload)
                message = str(caught.exception)
                self.assertTrue(message.startswith(label), message)
                self.assertNotIn(SECRET_MARKER, message)
            for secret_label in (
                    'token=' + SECRET_MARKER, 'Bearer SYNTHETICTOKEN',
                    'sk-' + 'a' * 12, 'password: ' + SECRET_MARKER):
                payload = drill_payload()
                payload[field] = secret_label
                with self.assertRaises(
                        drills.EmergencyDrillSecretError) as caught:
                    store.create_drill(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    label + ' must not contain secret-like values')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            for pii_label in (PII_MARKER, '+61 400 123 456', '123456789',
                              'warden 987654321'):
                payload = drill_payload()
                payload[field] = pii_label
                with self.assertRaises(
                        drills.EmergencyDrillPIIError) as caught:
                    store.create_drill(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    label + ' must not contain personal data')
                self.assertNotIn(PII_MARKER, str(caught.exception))
                self.assertNotIn('987654321', str(caught.exception))

        for bad_date in (None, 123, '', '2027-02-30', '2027-3-5',
                         '20270315', datetime(2027, 3, 15,
                                              tzinfo=timezone.utc),
                         ['2027-03-15']):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.create_drill(TENANT_A, **drill_payload(
                    drill_label='Synthetic Bad Date',
                    planned_date=bad_date))
            self.assertEqual(
                str(caught.exception),
                'planned_date must be a valid YYYY-MM-DD date')

        for field, max_value in (('participant_count', 1000000),
                                 ('duration_minutes', 10080)):
            for bad_count in (None, True, False, -1, max_value + 1, 1.5,
                              '25', [], float(2)):
                payload = drill_payload()
                payload['drill_label'] = 'Synthetic Bad Count'
                payload[field] = bad_count
                with self.assertRaises(
                        drills.EmergencyDrillValidationError) as caught:
                    store.create_drill(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    f'{field} must be an integer from 0 to {max_value}')

        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.create_drill(TENANT_A, **drill_payload(
                    drill_label='Synthetic Bad Actor', actor=bad_actor))
            self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = store.create_drill(
            TENANT_A, **drill_payload(
                drill_label='Synthetic Redacted Actor',
                actor='token=' + SECRET_MARKER))
        self.assertEqual(redacted['created_by'], drills.REDACTED)
        self.assertEqual(
            store.list_history(TENANT_A, redacted['drill_id'])[0]['actor'],
            drills.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_history(TENANT_A, limit=500), sort_keys=True))

        for bad_id in ('', 'drl_', 'drl_123', 'DRL_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'drl_' + 'G' * 24,
                       'drl_' + 'a' * 25, 123, [], '\ud800'):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.create_drill(
                    TENANT_A, **drill_payload(
                        drill_label='Synthetic Bad Drill Id'),
                    drill_id=bad_id)
            self.assertEqual(str(caught.exception), 'drill_id is invalid')

        for extra in (
                {'price': 10}, {'cost': 10}, {'currency': 'AUD'},
                {'customer': SECRET_MARKER}, {'contact': 'Synthetic'},
                {'email': PII_MARKER}, {'phone': '+61 400 123 456'},
                {'address': 'Synthetic Address'},
                {'authority': SECRET_MARKER}, {'token': SECRET_MARKER},
                {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.create_drill(TENANT_A, **drill_payload(
                    drill_label='Synthetic Extra Field', **extra))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(PII_MARKER, str(caught.exception))

        entries_before = store.list_drills(TENANT_A, limit=500)['items']
        history_before = store.list_history(TENANT_A, limit=500)
        explicit = store.create_drill(
            TENANT_A, **drill_payload(
                drill_label='Synthetic Explicit Drill'), drill_id=DRL_A)
        self.assertEqual(explicit['drill_id'], DRL_A)
        with self.assertRaises(
                drills.EmergencyDrillConflictError) as caught:
            store.create_drill(
                TENANT_A, **drill_payload(
                    drill_label='Synthetic Explicit Duplicate'),
                drill_id=DRL_A)
        self.assertEqual(
            str(caught.exception), 'Emergency drill already exists')
        tenant_b = store.create_drill(
            TENANT_B, **drill_payload(
                drill_label='Synthetic Explicit Drill'), drill_id=DRL_A)
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['drill_id'], DRL_A)
        self.assertEqual(store.list_drills(TENANT_B)['items'], [tenant_b])
        self.assertEqual(store.get_drill(TENANT_A, DRL_A), explicit)
        duplicate_label_other = store.create_drill(
            TENANT_A, **drill_payload(
                drill_label='Synthetic Explicit Drill',
                planned_date='2027-04-01'))
        self.assertNotEqual(
            duplicate_label_other['drill_id'], explicit['drill_id'])
        self.assertNotIn(SECRET_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))


class LifecycleListingTests(unittest.TestCase):
    def test_lifecycle_completed_cancelled_idempotency_errors_and_history(self):
        clock = FakeClock(BASE)
        store = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        one = store.create_drill(TENANT_A, **drill_payload(
            drill_label='Synthetic Lifecycle One'))
        eid = one['drill_id']
        clock.value = BASE + 10 * MINUTE
        completed = store.complete_drill(
            TENANT_A, eid, actor='token=' + SECRET_MARKER)
        self.assertEqual(completed['status'], 'completed')
        self.assertIs(completed['is_completed'], True)
        self.assertIs(completed['is_planned'], False)
        self.assertEqual(completed['revision'], 2)
        self.assertEqual(completed['completed_at'], iso(BASE + 10 * MINUTE))
        self.assertIsNone(completed['cancelled_at'])
        self.assertEqual(completed['updated_by'], drills.REDACTED)
        self.assertEqual(completed['created_at'], iso(BASE))
        history = store.list_history(TENANT_A, eid, limit=500)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed'])
        self.assertEqual(history[1]['detail'], {
            'from_status': 'planned',
            'to_status': 'completed',
            'revision': 2,
        })
        self.assertEqual(history[1]['actor'], drills.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(history, sort_keys=True))

        clock.value = BASE + 15 * MINUTE
        history_before = store.list_history(TENANT_A, limit=500)
        noop = store.complete_drill(TENANT_A, eid)
        self.assertEqual(noop['status'], 'completed')
        self.assertEqual(noop['revision'], 2)
        self.assertEqual(noop['completed_at'], iso(BASE + 10 * MINUTE))
        self.assertEqual(noop['updated_at'], iso(BASE + 10 * MINUTE))
        noop_set = store.set_status(TENANT_A, eid, 'completed')
        self.assertEqual(noop_set, noop)
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)
        for target in ('planned', 'cancelled'):
            with self.assertRaises(
                    drills.EmergencyDrillStateError) as caught:
                store.set_status(TENANT_A, eid, target)
            self.assertEqual(
                str(caught.exception),
                'Completed emergency drill cannot change status')
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)

        clock.value = BASE + 20 * MINUTE
        two = store.create_drill(TENANT_A, **drill_payload(
            drill_label='Synthetic Lifecycle Two'))
        clock.value = BASE + 25 * MINUTE
        cancelled = store.cancel_drill(
            TENANT_A, two['drill_id'], actor='ops')
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(cancelled['revision'], 2)
        self.assertEqual(cancelled['cancelled_at'], iso(BASE + 25 * MINUTE))
        self.assertIsNone(cancelled['completed_at'])
        self.assertEqual(cancelled['updated_by'], 'ops')
        noop_cancel = store.cancel_drill(TENANT_A, two['drill_id'])
        self.assertEqual(noop_cancel['revision'], 2)
        for target in ('planned', 'completed'):
            with self.assertRaises(
                    drills.EmergencyDrillStateError) as caught:
                store.set_status(TENANT_A, two['drill_id'], target)
            self.assertEqual(
                str(caught.exception),
                'Cancelled emergency drill cannot change status')

        clock.value = BASE + 30 * MINUTE
        three = store.create_drill(TENANT_A, **drill_payload(
            drill_label='Synthetic Lifecycle Three'))
        plus8 = timezone(timedelta(hours=8))
        explicit_done = store.complete_drill(
            TENANT_A, three['drill_id'],
            at=(BASE + 35 * MINUTE).astimezone(plus8))
        self.assertEqual(explicit_done['completed_at'],
                         iso(BASE + 35 * MINUTE))
        self.assertEqual(explicit_done['updated_at'],
                         iso(BASE + 35 * MINUTE))
        self.assertEqual(explicit_done['status_changed_at'],
                         iso(BASE + 35 * MINUTE))
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            store.set_status(TENANT_A, third_id := three['drill_id'],
                             'archived')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: planned, completed, cancelled')
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            store.complete_drill(
                TENANT_A, two['drill_id'], at=datetime(2026, 12, 22))
        self.assertEqual(
            str(caught.exception),
            'at must be a timezone-aware timestamp')
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            store.complete_drill(TENANT_A, three['drill_id'],
                                 actor='bad\x00actor')
        self.assertEqual(str(caught.exception), 'actor is invalid')
        with self.assertRaises(
                drills.EmergencyDrillNotFoundError) as caught:
            store.complete_drill(TENANT_A, DRL_B)
        self.assertEqual(str(caught.exception), 'Emergency drill not found')
        with self.assertRaises(
                drills.EmergencyDrillNotFoundError) as caught:
            store.cancel_drill(TENANT_B, three['drill_id'])
        self.assertEqual(str(caught.exception), 'Emergency drill not found')
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            store.get_drill(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'drill_id is invalid')
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            store.list_drills(TENANT_A, status='done')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: planned, completed, cancelled')
        self.assertEqual(third_id, three['drill_id'])
        self.assertEqual(store.get_drill(TENANT_A, three['drill_id']),
                         explicit_done)

    def test_list_filters_pagination_summary_isolation_and_history(self):
        clock = FakeClock(BASE)
        store = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        specs = (
            ('Synthetic Site A', 'Synthetic Type Evacuation',
             '2027-03-15', 10, 15),
            ('Synthetic Site A', 'Synthetic Type Fire', '2027-04-01', 20, 30),
            ('Synthetic Site A', 'Synthetic Type Evacuation',
             '2027-05-01', 30, 45),
            ('Synthetic Site B', 'Synthetic Type Fire', '2027-06-01', 40, 60),
            ('Synthetic Site B', 'Synthetic Type Medical',
             '2027-07-01', 50, 90),
        )
        ids = []
        for index, (site, dtype, planned, people, minutes) in enumerate(specs):
            clock.value = BASE + index * SECOND
            item = store.create_drill(
                TENANT_A, **drill_payload(
                    drill_label=f'Synthetic Listing Drill {index}',
                    site_label=site, drill_type_label=dtype,
                    planned_date=planned, participant_count=people,
                    duration_minutes=minutes))
            ids.append(item['drill_id'])
        clock.value = BASE + 5 * SECOND
        tenant_b = store.create_drill(
            TENANT_B, **drill_payload(
                drill_label='Synthetic Listing Tenant B'), drill_id=DRL_A)
        clock.value = BASE + 10 * MINUTE
        store.complete_drill(TENANT_A, ids[0], actor='ops')
        clock.value = BASE + 11 * MINUTE
        store.cancel_drill(TENANT_A, ids[1], actor='ops')
        clock.value = BASE + 12 * MINUTE
        store.complete_drill(TENANT_A, ids[4], actor='ops')

        listed = store.list_drills(TENANT_A, limit=500)
        self.assertEqual(listed['count'], 5)
        self.assertEqual([item['drill_id'] for item in listed['items']],
                         [ids[4], ids[3], ids[2], ids[1], ids[0]])
        by_id = {item['drill_id']: item for item in listed['items']}
        self.assertEqual(by_id[ids[0]]['status'], 'completed')
        self.assertEqual(by_id[ids[1]]['status'], 'cancelled')
        self.assertEqual(by_id[ids[2]]['status'], 'planned')
        self.assertEqual(by_id[ids[3]]['status'], 'planned')
        self.assertEqual(by_id[ids[4]]['status'], 'completed')
        self.assertEqual([item['created_at'] for item in listed['items']],
                         [iso(BASE + index * SECOND)
                          for index in (4, 3, 2, 1, 0)])
        self.assertEqual(store.list_drills(TENANT_B)['items'], [tenant_b])
        self.assertEqual(store.get_drill(TENANT_A, ids[0]),
                         by_id[ids[0]])
        self.assertIsNone(store.get_drill(TENANT_A, DRL_A))
        self.assertEqual(store.get_drill(TENANT_B, DRL_A), tenant_b)
        self.assertIsNone(store.get_drill(TENANT_C, ids[0]))
        self.assertEqual(store.list_drills(TENANT_C)['items'], [])

        def listed_ids(**kwargs):
            return [item['drill_id'] for item in store.list_drills(
                TENANT_A, limit=500, **kwargs)['items']]

        self.assertEqual(listed_ids(status='completed'), [ids[4], ids[0]])
        self.assertEqual(listed_ids(status='cancelled'), [ids[1]])
        self.assertEqual(listed_ids(status='planned'), [ids[3], ids[2]])
        self.assertEqual(
            listed_ids(site_label='  SYNTHETIC   SITE A  '),
            [ids[2], ids[1], ids[0]])
        self.assertEqual(listed_ids(drill_type_label='SYNTHETIC TYPE FIRE'),
                         [ids[3], ids[1]])
        self.assertEqual(
            listed_ids(site_label='Synthetic Site A',
                       drill_type_label='Synthetic Type Evacuation'),
            [ids[2], ids[0]])
        self.assertEqual(
            listed_ids(site_label='Synthetic Site B', status='planned'),
            [ids[3]])
        full = [ids[4], ids[3], ids[2], ids[1], ids[0]]
        for offset in range(len(full) + 2):
            page = store.list_drills(TENANT_A, limit=1, offset=offset)
            self.assertEqual([item['drill_id'] for item in page['items']],
                             full[offset:offset + 1])
        self.assertEqual(store.list_drills(
            TENANT_A, limit=500, offset=100000), {'items': [], 'count': 0})
        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.list_drills(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.list_drills(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        with self.assertRaises(
                drills.EmergencyDrillSecretError) as caught:
            store.list_drills(TENANT_A, site_label='token=' + SECRET_MARKER)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(drills.EmergencyDrillPIIError) as caught:
            store.list_drills(TENANT_A, drill_type_label=PII_MARKER)
        self.assertEqual(
            str(caught.exception),
            'drill_type_label must not contain personal data')
        for bad_id in ('', 'drl_', 'drl_123', 'DRL_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'drl_' + 'G' * 24,
                       'drl_' + 'a' * 25, 123, None, []):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.get_drill(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception), 'drill_id is invalid')
        for bad_tenant in (None, '', 'bad tenant'):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.list_drills(bad_tenant)
            self.assertEqual(
                str(caught.exception), 'A valid tenant_id is required')

        self.assertEqual(store.status_summary(TENANT_A), {
            'tenant_id': TENANT_A,
            'total': 5,
            'planned': 2,
            'completed': 2,
            'cancelled': 1,
            'total_participants': 150,
            'total_duration_minutes': 240,
        })
        self.assertEqual(store.status_summary(TENANT_B), {
            'tenant_id': TENANT_B,
            'total': 1,
            'planned': 1,
            'completed': 0,
            'cancelled': 0,
            'total_participants': 25,
            'total_duration_minutes': 45,
        })
        self.assertEqual(store.status_summary(TENANT_C), {
            'tenant_id': TENANT_C,
            'total': 0,
            'planned': 0,
            'completed': 0,
            'cancelled': 0,
            'total_participants': 0,
            'total_duration_minutes': 0,
        })

        history_a = store.list_history(TENANT_A, limit=500)
        self.assertEqual(len(history_a), 8)
        self.assertEqual([row['event_id'] for row in history_a],
                         sorted(row['event_id'] for row in history_a))
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in history_a))
        self.assertEqual([row['action'] for row in history_a],
                         ['created'] * 5 + ['status_changed'] * 3)
        self.assertEqual([row['drill_id'] for row in history_a[:5]], ids)
        self.assertEqual([row['drill_id'] for row in history_a[5:]],
                         [ids[0], ids[1], ids[4]])
        self.assertEqual(
            [row['action'] for row in store.list_history(TENANT_A, ids[0])],
            ['created', 'status_changed'])
        self.assertEqual(
            [row['drill_id'] for row in store.list_history(
                TENANT_A, action='created', limit=500)], ids)
        self.assertEqual(
            [row['drill_id'] for row in store.list_history(
                TENANT_A, action='status_changed', limit=500)],
            [ids[0], ids[1], ids[4]])
        for offset in range(len(history_a) + 2):
            page = store.list_history(TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, history_a[offset:offset + 2])
        self.assertEqual(store.list_history(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_audit(TENANT_A, limit=500), history_a)
        self.assertEqual(store.list_events(TENANT_A, limit=500), history_a)
        self.assertEqual(store.drill_history(TENANT_A, limit=500), history_a)
        history_b = store.list_history(TENANT_B, limit=500)
        self.assertEqual(len(history_b), 1)
        self.assertEqual(history_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(history_b[0]['drill_id'], DRL_A)
        self.assertEqual(store.list_history(TENANT_C), [])
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            store.list_history(TENANT_A, action='deleted')
        self.assertEqual(
            str(caught.exception),
            'action must be one of: created, status_changed')
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            store.list_history(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'drill_id is invalid')
        for bad_limit in (0, 501, True, '2'):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.list_history(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0'):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.list_history(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        self.assertEqual(store.list_history(TENANT_A, limit=500), history_a)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            history_a + history_b, sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            history_a + history_b + [tenant_b], sort_keys=True))


class PersistenceConcurrencyHygieneTests(unittest.TestCase):
    def test_persistence_reopen_schema_raw_bytes_no_delete_triggers_closed(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-drills' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = drills.PilotEmergencyDrillRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            first = store.create_drill(
                TENANT_A, **drill_payload(
                    drill_label='Synthetic Persisted One',
                    actor='token=' + SECRET_MARKER))
            self.assertEqual(first['created_by'], drills.REDACTED)
            second = store.create_drill(
                TENANT_A, **drill_payload(
                    drill_label='Synthetic Persisted Two',
                    site_label='Synthetic Site B',
                    drill_type_label='Synthetic Type Fire',
                    planned_date='2027-04-01', participant_count=40,
                    duration_minutes=60, actor='ops'))
            clock.value = BASE + 10 * MINUTE
            completed = store.complete_drill(
                TENANT_A, second['drill_id'], actor='ops')
            history_before = store.list_history(TENANT_A, limit=500)
            self.assertEqual(len(history_before), 3)
            self.assertEqual(
                [row['action'] for row in history_before],
                ['created', 'created', 'status_changed'])
            self.assertEqual(
                [row['actor'] for row in history_before],
                [drills.REDACTED, 'ops', 'ops'])
            self.assertNotIn(SECRET_MARKER, json.dumps(
                history_before, sort_keys=True))

            with self.assertRaises(
                    drills.EmergencyDrillSecretError) as caught:
                store.create_drill(
                    TENANT_A, **drill_payload(
                        drill_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(drills.EmergencyDrillPIIError) as caught:
                store.create_drill(
                    TENANT_A, **drill_payload(drill_label=PII_MARKER))
            self.assertNotIn(PII_MARKER, str(caught.exception))
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                store.create_drill(
                    TENANT_A, **drill_payload(
                        drill_label='Synthetic Rejected Extra',
                        authority=SECRET_MARKER))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A, limit=500),
                             history_before)

            columns = set()
            for table in (drills.DRILLS_TABLE, drills.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'name', 'person', 'email', 'phone', 'address',
                    'customer', 'contact', 'price', 'cost', 'currency',
                    'secret', 'credential', 'password', 'token', 'cookie',
                    'authorization', 'api_key', 'notes', 'authority',
                    'feed', 'device', 'invoice', 'payment', 'regulator',
                    'cert'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'drill_id', 'drill_label', 'drill_label_key',
                'site_label', 'site_key', 'drill_type_label',
                'drill_type_key', 'planned_date', 'participant_count',
                'duration_minutes', 'raw_status', 'created_at', 'created_by',
                'updated_at', 'updated_by', 'status_changed_at',
                'completed_at', 'cancelled_at', 'revision', 'event_id',
                'action', 'actor', 'at', 'detail',
            })
            self.assertEqual(len(columns), 25)
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

            store.close()
            store.close()
            reopened = drills.PilotEmergencyDrillRegistry(
                path, now=lambda: BASE + 20 * MINUTE)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_drill(
                TENANT_A, first['drill_id']), first)
            self.assertEqual(reopened.get_drill(
                TENANT_A, second['drill_id']), completed)
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_before)
            reopened_list = reopened.list_drills(TENANT_A, limit=500)
            self.assertEqual(
                [item['drill_id'] for item in reopened_list['items']],
                [first['drill_id'], second['drill_id']])
            self.assertEqual(reopened_list['items'][0]['status'], 'planned')
            self.assertEqual(reopened_list['items'][1]['status'], 'completed')
            self.assertEqual(reopened.status_summary(TENANT_A), {
                'tenant_id': TENANT_A,
                'total': 2,
                'planned': 1,
                'completed': 1,
                'cancelled': 0,
                'total_participants': 65,
                'total_duration_minutes': 105,
            })

            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_emergency_drills'
                    ' WHERE tenant_id=? AND drill_id=?',
                    (TENANT_A, first['drill_id']))
            reopened._db.rollback()
            for column, value in (
                    ('drill_label', 'Tampered Drill'),
                    ('drill_label_key', 'tampered drill'),
                    ('site_label', 'Tampered Site'),
                    ('site_key', 'tampered site'),
                    ('drill_type_label', 'Tampered Type'),
                    ('drill_type_key', 'tampered type'),
                    ('planned_date', '2026-12-22'),
                    ('participant_count', 0),
                    ('duration_minutes', 0),
                    ('created_at', iso(BASE + timedelta(days=1))),
                    ('created_by', 'mallory')):
                with self.assertRaises(sqlite3.Error):
                    reopened._db.execute(
                        'UPDATE pilot_emergency_drills SET '
                        f'{column}=?, revision=revision+1'
                        ' WHERE tenant_id=? AND drill_id=?',
                        (value, TENANT_A, first['drill_id']))
                reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_emergency_drills SET revision=1'
                    ' WHERE tenant_id=? AND drill_id=?',
                    (TENANT_A, second['drill_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_emergency_drills SET raw_status='planned',"
                    ' revision=revision+1'
                    ' WHERE tenant_id=? AND drill_id=?',
                    (TENANT_A, first['drill_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_emergency_drills SET raw_status='completed',"
                    ' revision=revision+1'
                    ' WHERE tenant_id=? AND drill_id=?',
                    (TENANT_A, second['drill_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_emergency_drill_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_emergency_drill_events'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_before)
            self.assertEqual(reopened.get_drill(
                TENANT_A, first['drill_id']), first)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

        closed = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        entry = closed.create_drill(TENANT_A, **drill_payload())
        closed.close()
        closed.close()
        calls = (
            lambda: closed.create_drill(TENANT_A, **drill_payload()),
            lambda: closed.get_drill(TENANT_A, entry['drill_id']),
            lambda: closed.list_drills(TENANT_A),
            lambda: closed.status_summary(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, entry['drill_id'], 'completed'),
            lambda: closed.complete_drill(TENANT_A, entry['drill_id']),
            lambda: closed.cancel_drill(TENANT_A, entry['drill_id']),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.list_audit(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(
                    drills.EmergencyDrillStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Emergency drill registry storage unavailable')

    def test_concurrent_limit_duplicate_ids_retry_and_generator(self):
        limited = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE), max_drills_per_tenant=5)
        self.addCleanup(limited.close)

        def attempt_unique(index):
            try:
                return limited.create_drill(
                    TENANT_A, **drill_payload(
                        drill_label=f'Synthetic Limited Drill {index}'))
            except drills.EmergencyDrillLimitError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(attempt_unique, range(12)))
        succeeded = [item for item in results if isinstance(item, dict)]
        limited_errors = [item for item in results
                          if isinstance(item,
                                        drills.EmergencyDrillLimitError)]
        self.assertEqual(len(succeeded), 5)
        self.assertEqual(len(limited_errors), 7)
        self.assertTrue(all(
            str(item) == 'Emergency drill limit reached for this tenant'
            for item in limited_errors))
        self.assertEqual(len(limited.list_drills(
            TENANT_A, limit=500)['items']), 5)
        self.assertEqual(len(limited.list_history(
            TENANT_A, action='created', limit=500)), 5)
        other = limited.create_drill(TENANT_B, **drill_payload())
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_drills(
            TENANT_A, limit=500)['items']), 5)

        dup_store = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE), max_drills_per_tenant=50)
        self.addCleanup(dup_store.close)

        def attempt_duplicate_id(index):
            try:
                return dup_store.create_drill(
                    TENANT_A, **drill_payload(
                        drill_label=f'Synthetic Duplicate Id {index}'),
                    drill_id=DRL_A)
            except drills.EmergencyDrillConflictError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            dup_results = list(pool.map(attempt_duplicate_id, range(8)))
        dup_winners = [item for item in dup_results
                       if isinstance(item, dict)]
        dup_conflicts = [item for item in dup_results
                         if isinstance(item,
                                       drills.EmergencyDrillConflictError)]
        self.assertEqual(len(dup_winners), 1)
        self.assertEqual(len(dup_conflicts), 7)
        self.assertEqual(len(dup_store.list_drills(
            TENANT_A, limit=500)['items']), 1)
        self.assertEqual(len(dup_store.list_history(TENANT_A)), 1)

        colliding_values = iter([
            'drl_' + '0' * 23 + '1',
            'drl_' + '0' * 23 + '1',
            'drl_' + '0' * 23 + '2',
        ])

        def colliding_generator(prefix):
            self.assertEqual(prefix, 'drl_')
            return next(colliding_values)

        retry = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=colliding_generator)
        self.addCleanup(retry.close)
        retry_first = retry.create_drill(
            TENANT_A, **drill_payload(drill_label='Synthetic Retry One'))
        retry_second = retry.create_drill(
            TENANT_A, **drill_payload(drill_label='Synthetic Retry Two'))
        self.assertEqual(retry_first['drill_id'], 'drl_' + '0' * 23 + '1')
        self.assertEqual(retry_second['drill_id'], 'drl_' + '0' * 23 + '2')
        self.assertEqual(len(retry.list_history(TENANT_A)), 2)

        constant_id = 'drl_' + 'a' * 24
        exhausted = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: constant_id)
        self.addCleanup(exhausted.close)
        exhausted.create_drill(
            TENANT_A, **drill_payload(drill_label='Synthetic Exhausted One'))
        with self.assertRaises(drills.EmergencyDrillStorageError) as caught:
            exhausted.create_drill(
                TENANT_A, **drill_payload(
                    drill_label='Synthetic Exhausted Two'))
        self.assertEqual(
            str(caught.exception), 'Could not allocate emergency drill id')
        self.assertEqual(len(exhausted.list_drills(
            TENANT_A, limit=500)['items']), 1)
        self.assertEqual(len(exhausted.list_history(TENANT_A)), 1)

    def test_clock_formats_explicit_at_import_schema_and_honesty_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_item = aware.create_drill(TENANT_A, **drill_payload())
        self.assertEqual(aware_item['created_at'], iso(BASE))
        self.assertEqual(aware.list_history(TENANT_A)[0]['at'], iso(BASE))
        epoch = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_drill(
            TENANT_A, **drill_payload())['created_at'], iso(BASE))
        iso_clock = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=lambda: '2026-12-22T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_drill(
            TENANT_A, **drill_payload())['created_at'], iso(BASE))

        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 22),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = drills.PilotEmergencyDrillRegistry(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                bad_store.create_drill(TENANT_A, **drill_payload())
            self.assertEqual(
                str(caught.exception),
                'Emergency drill registry clock is invalid')
            self.assertEqual(bad_store.list_drills(TENANT_A)['items'], [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])
            self.assertEqual(bad_store.status_summary(TENANT_A)['total'], 0)

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(
                drills.EmergencyDrillValidationError) as caught:
            raising.create_drill(TENANT_A, **drill_payload())
        self.assertEqual(
            str(caught.exception),
            'Emergency drill registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_history(TENANT_A), [])

        override = drills.PilotEmergencyDrillRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(override.close)
        override.create_drill(
            TENANT_A, **drill_payload(drill_label='Synthetic Clock One'))
        override._now = FakeClock('bad clock value')
        moment = BASE + 5 * MINUTE
        second = override.create_drill(
            TENANT_A, **drill_payload(drill_label='Synthetic Clock Two'),
            at=moment.astimezone(plus8))
        self.assertEqual(second['created_at'], iso(moment))
        self.assertEqual(override.list_history(TENANT_A)[-1]['at'],
                         iso(moment))
        history_before = override.list_history(TENANT_A, limit=500)
        for bad_at in ('bad', datetime(2026, 12, 22), True, [], SECRET_MARKER,
                       '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                override.create_drill(
                    TENANT_A, **drill_payload(
                        drill_label='Synthetic Bad Explicit At'), at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    drills.EmergencyDrillValidationError) as caught:
                override.complete_drill(
                    TENANT_A, second['drill_id'], at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
        self.assertEqual(override.list_history(TENANT_A, limit=500),
                         history_before)
        completed = override.complete_drill(
            TENANT_A, second['drill_id'],
            at=(moment + SECOND).astimezone(plus8))
        self.assertEqual(completed['completed_at'], iso(moment + SECOND))
        self.assertEqual(completed['updated_at'], iso(moment + SECOND))

        source = Path(drills.__file__).read_text(encoding='utf-8')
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

        self.assertIn('NOT YET READY FOR PILOTS', drills.__doc__)
        self.assertIn('caller-supplied', drills.__doc__.lower())
        self.assertIn('emergency', drills.__doc__.lower())
        self.assertIn("'caller_supplied_only': True", source)
        self.assertIn("'real_drill_verified': False", source)
        self.assertIn("'external_calls': 0", source)
        for payload in (aware_item, second, completed):
            self.assertEqual(payload['record_source'],
                             'caller_supplied_synthetic')
            self.assertIs(payload['caller_supplied_only'], True)
            self.assertIs(payload['real_drill_verified'], False)
            self.assertEqual(payload['caller_supplied_notice'],
                             drills.CALLER_SUPPLIED_NOTICE)
            self.assertEqual(payload['external_calls'], 0)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [aware_item, second, completed,
             override.list_history(TENANT_A, limit=500)], sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            [aware_item, second, completed,
             override.list_history(TENANT_A, limit=500)], sort_keys=True))


if __name__ == '__main__':
    unittest.main()
