"""A460 deterministic synthetic tests for pilot status component registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real status page,
real uptime, customers, prices, email, notifications, network, provider,
deployment, secrets or external calls. Covers component registration, status
labels/change history, current-status derivation at explicit/injected UTC
instants, A325-composed uptime-window rollups, append-only audit events,
private 0600/0700 storage, retention triggers, caps, tenant isolation and fixed
secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_status_components as sc

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
MICRO = timedelta(microseconds=1)
DAY_US = 86400 * 1000000
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
COMP_A = 'cmp_' + 'a' * 24
COMP_B = 'cmp_' + 'b' * 24
CHANGE_A = 'chg_' + 'a' * 24
CHANGE_B = 'chg_' + 'b' * 24
SECRET_MARKER = 'SYNTHETIC-A460-SECRET-MARKER-17'
EMAIL_FIXTURE = 'synthetic.person@example.invalid'
PHONE_FIXTURE = '+61 400 777 019'
URL_FIXTURE = 'https://example.invalid/synthetic-status'


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


class FakeClock:
    def __init__(self, value):
        self.value = value
        self.calls = 0

    def __call__(self):
        self.calls += 1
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


class PrefixIds:
    def __init__(self, mapping):
        self._values = {
            prefix: list(values) for prefix, values in mapping.items()}
        self._index = {prefix: 0 for prefix in mapping}

    def __call__(self, prefix):
        values = self._values[prefix]
        index = self._index.get(prefix, 0)
        self._index[prefix] = index + 1
        return values[min(index, len(values) - 1)]


COMPONENT_KEYS = {
    'component_id', 'tenant_id', 'component_label', 'current_status',
    'current_since', 'is_operational', 'is_degraded', 'is_outage',
    'is_maintenance', 'status_change_count', 'visible_change_count',
    'registered_at', 'registered_by', 'evaluated_at', 'record_source',
    'public_status_page', 'real_uptime_claim', 'notification_sent',
    'email_sent', 'external_calls',
}
CHANGE_KEYS = {
    'change_id', 'tenant_id', 'component_id', 'sequence', 'status',
    'previous_status', 'changed_at', 'recorded_at', 'recorded_by',
    'record_source', 'public_status_page', 'real_uptime_claim',
    'notification_sent', 'email_sent', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'component_id', 'action', 'actor', 'at',
    'detail', 'record_source', 'public_status_page', 'real_uptime_claim',
    'notification_sent', 'email_sent', 'external_calls',
}
ROLLUP_KEYS = {
    'tenant_id', 'component_id', 'component_label', 'period_start',
    'period_end', 'evaluated_at', 'period_microseconds',
    'known_microseconds', 'unclassified_microseconds',
    'uptime_microseconds', 'downtime_microseconds', 'uptime_percent',
    'uptime_ratio', 'status_microseconds', 'status_segments',
    'availability_basis', 'availability_report', 'composition',
    'record_source', 'public_status_page', 'real_uptime_claim',
    'notification_sent', 'email_sent', 'external_calls',
}


class BaseCase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock(BASE + 5 * DAY))
        kwargs.setdefault('id_generator', DeterministicIds())
        store = sc.PilotStatusComponentRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_flags(self, payload):
        self.assertEqual(payload['record_source'],
                         'caller_supplied_synthetic')
        self.assertIs(payload['public_status_page'], False)
        self.assertIs(payload['real_uptime_claim'], False)
        self.assertIs(payload['notification_sent'], False)
        self.assertIs(payload['email_sent'], False)
        self.assertEqual(payload['external_calls'], 0)


class ConstructorStorageTests(BaseCase):
    def test_constants_constructor_storage_aliases_bounds_closed(self):
        self.assertEqual(sc.COMPONENTS_TABLE, 'pilot_status_components')
        self.assertEqual(sc.CHANGES_TABLE,
                         'pilot_status_component_changes')
        self.assertEqual(sc.EVENTS_TABLE, 'pilot_status_component_events')
        self.assertEqual(sc.COMPONENT_ID_PREFIX, 'cmp_')
        self.assertEqual(sc.COMPONENT_ID_PATTERN, r'^cmp_[0-9a-f]{24}$')
        self.assertEqual(sc.CHANGE_ID_PREFIX, 'chg_')
        self.assertEqual(sc.CHANGE_ID_PATTERN, r'^chg_[0-9a-f]{24}$')
        self.assertEqual(sc.COMPONENT_STATUSES,
                         ('operational', 'degraded', 'outage',
                          'maintenance'))
        self.assertEqual(sc.EVENT_ACTIONS,
                         ('component_registered', 'status_changed'))
        self.assertEqual(sc.DEFAULT_MAX_COMPONENTS_PER_TENANT, 200)
        self.assertEqual(sc.HARD_MAX_COMPONENTS_PER_TENANT, 1000)
        self.assertEqual(sc.DEFAULT_MAX_CHANGES_PER_COMPONENT, 2000)
        self.assertEqual(sc.HARD_MAX_CHANGES_PER_COMPONENT, 10000)
        self.assertEqual(sc.DEFAULT_MAX_EVENTS_PER_TENANT, 20000)
        self.assertEqual(sc.HARD_MAX_EVENTS_PER_TENANT, 100000)
        self.assertEqual(sc.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(sc.MAX_LIST_LIMIT, 500)
        self.assertEqual(sc.MAX_LIST_OFFSET, 100000)
        self.assertEqual(sc.REDACTED, '[REDACTED]')
        self.assertIs(sc.PilotStatusComponentStore,
                      sc.PilotStatusComponentRegistry)
        self.assertIs(sc.StatusComponentRegistry,
                      sc.PilotStatusComponentRegistry)
        self.assertIs(sc.StatusComponentStore,
                      sc.PilotStatusComponentRegistry)
        self.assertEqual(sc.StatusComponentValidationError.status, 422)
        self.assertEqual(sc.StatusComponentNotFoundError.status, 404)
        self.assertEqual(sc.StatusComponentConflictError.status, 409)
        self.assertEqual(sc.StatusComponentLimitError.status, 409)
        self.assertEqual(sc.StatusComponentStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(
                    sc.StatusComponentValidationError):
                sc.PilotStatusComponentRegistry(':memory:', now=bad_now)
        for bad_gen in (42, 'ids', []):
            with self.assertRaises(
                    sc.StatusComponentValidationError):
                sc.PilotStatusComponentRegistry(
                    ':memory:', id_generator=bad_gen)
        for kw, upper in (
                ('max_components_per_tenant', 1000),
                ('max_changes_per_component', 10000),
                ('max_events_per_tenant', 100000)):
            for bad_value in (None, 0, -1, True, 1.5, '2', upper + 1):
                with self.assertRaises(
                        sc.StatusComponentValidationError) as caught:
                    sc.PilotStatusComponentRegistry(
                        ':memory:', **{kw: bad_value})
                self.assertIn(kw, str(caught.exception))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        sc.StatusComponentStorageError) as caught:
                    sc.PilotStatusComponentRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Status component registry storage unavailable')

        with sc.PilotStatusComponentRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds()) as store:
            component = store.register_component(
                TENANT_A, component_label='Synthetic API')
            self.assertEqual(component['component_id'], 'cmp_' + f'{0:024x}')
            self.assertEqual(component['current_status'], 'operational')
            self.assertEqual(
                store.get_component(TENANT_A, component['component_id']),
                component)
            changes = store.list_changes(
                TENANT_A, component['component_id'])
            self.assertEqual(changes[0]['change_id'],
                             'chg_' + f'{0:024x}')
        store.close()
        store.close()
        calls = (
            lambda: store.register_component(
                TENANT_A, component_label='Synthetic Closed'),
            lambda: store.get_component(TENANT_A, COMP_A),
            lambda: store.list_components(TENANT_A),
            lambda: store.status_summary(TENANT_A),
            lambda: store.list_changes(TENANT_A, COMP_A),
            lambda: store.get_change(TENANT_A, CHANGE_A),
            lambda: store.list_events(TENANT_A),
            lambda: store.record_status_change(
                TENANT_A, COMP_A, 'degraded'),
            lambda: store.uptime_window(
                TENANT_A, COMP_A, period_start=BASE),
            lambda: store.uptime_rollup(TENANT_A, period_start=BASE),
        )
        for call in calls:
            with self.assertRaises(
                    sc.StatusComponentStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Status component registry storage unavailable')

    def test_id_generator_collision_retry_invalid_and_exhaustion(self):
        def raising(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        bad = self.make_store(
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        with self.assertRaises(
                sc.StatusComponentValidationError) as caught:
            bad.register_component(TENANT_A, component_label='Bad Id')
        self.assertEqual(
            str(caught.exception),
            'status component id generator is invalid')
        self.assertEqual(bad.status_summary(TENANT_A)['total'], 0)
        self.assertEqual(bad.list_events(TENANT_A), [])

        raising_store = self.make_store(id_generator=raising)
        with self.assertRaises(
                sc.StatusComponentValidationError) as caught:
            raising_store.register_component(
                TENANT_A, component_label='Raising Id')
        self.assertEqual(
            str(caught.exception),
            'status component id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising_store.status_summary(TENANT_A)['total'], 0)
        self.assertEqual(raising_store.list_events(TENANT_A), [])

        bad_change = self.make_store(id_generator=PrefixIds({
            'cmp_': [COMP_A], 'chg_': ['bad_' + '0' * 24]}))
        with self.assertRaises(
                sc.StatusComponentValidationError) as caught:
            bad_change.register_component(
                TENANT_A, component_label='Bad Change Id')
        self.assertEqual(
            str(caught.exception),
            'status change id generator is invalid')
        self.assertEqual(bad_change.status_summary(TENANT_A)['total'], 0)
        self.assertEqual(bad_change.list_events(TENANT_A), [])

        retry = self.make_store(id_generator=PrefixIds({
            'cmp_': [COMP_A, COMP_A, COMP_B],
            'chg_': [
                'chg_' + f'{0:024x}', 'chg_' + f'{1:024x}'],
        }))
        first = retry.register_component(
            TENANT_A, component_label='Synthetic Retry One')
        second = retry.register_component(
            TENANT_A, component_label='Synthetic Retry Two')
        self.assertEqual(first['component_id'], COMP_A)
        self.assertEqual(second['component_id'], COMP_B)
        self.assertEqual(first['component_id'], COMP_A)
        self.assertEqual(
            len(retry.list_events(TENANT_A)), 2)
        self.assertEqual(
            retry.list_changes(TENANT_A, COMP_A)[0]['change_id'],
            'chg_' + f'{0:024x}')
        self.assertEqual(
            retry.list_changes(TENANT_A, COMP_B)[0]['change_id'],
            'chg_' + f'{1:024x}')

        component_only = self.make_store(id_generator=PrefixIds({
            'cmp_': [COMP_A], 'chg_': ['chg_' + f'{0:024x}']}))
        first_component = component_only.register_component(
            TENANT_A, component_label='Synthetic Only')
        self.assertEqual(first_component['component_id'], COMP_A)
        with self.assertRaises(
                sc.StatusComponentStorageError) as caught:
            component_only.register_component(
                TENANT_A, component_label='Synthetic Exhausted')
        self.assertEqual(
            str(caught.exception),
            'Could not allocate status component id')
        self.assertEqual(component_only.status_summary(TENANT_A)['total'], 1)
        self.assertEqual(len(component_only.list_events(TENANT_A)), 1)

        change_exhaust = self.make_store(id_generator=PrefixIds({
            'cmp_': [COMP_A, COMP_B], 'chg_': [CHANGE_A]}))
        comp = change_exhaust.register_component(
            TENANT_A, component_label='Synthetic Change Exhaust',
            at=BASE, changed_at=BASE)
        with self.assertRaises(
                sc.StatusComponentStorageError) as caught:
            change_exhaust.record_status_change(
                TENANT_A, comp['component_id'], 'degraded',
                changed_at=BASE + DAY, at=BASE + DAY)
        self.assertEqual(
            str(caught.exception),
            'Could not allocate status change id')
        self.assertEqual(
            len(change_exhaust.list_changes(TENANT_A,
                                            comp['component_id'])), 1)
        self.assertEqual(len(change_exhaust.list_events(TENANT_A)), 1)

        explicit_store = self.make_store()
        comp2 = explicit_store.register_component(
            TENANT_A, component_label='Synthetic Explicit',
            at=BASE, changed_at=BASE)
        cid2 = comp2['component_id']
        explicit = explicit_store.record_status_change(
            TENANT_A, cid2, 'degraded', changed_at=BASE + DAY,
            at=BASE + DAY, change_id=CHANGE_A)
        self.assertEqual(explicit['change_id'], CHANGE_A)
        with self.assertRaises(
                sc.StatusComponentConflictError) as caught:
            explicit_store.record_status_change(
                TENANT_A, cid2, 'outage', changed_at=BASE + 2 * DAY,
                at=BASE + 2 * DAY, change_id=CHANGE_A)
        self.assertEqual(str(caught.exception),
                         'Status change already exists')
        self.assertEqual(len(explicit_store.list_changes(TENANT_A, cid2)), 2)
        self.assertEqual(len(explicit_store.list_events(TENANT_A)), 2)


class RegistrationAndHistoryTests(BaseCase):
    def test_register_validation_duplicates_redaction_and_isolation(self):
        clock = FakeClock(BASE + 2 * DAY)
        store = self.make_store(now=clock, id_generator=DeterministicIds())
        component = store.register_component(
            TENANT_A, component_label='  Synthetic   API  ',
            initial_status='operational', changed_at=BASE,
            actor='  ops-admin  ', at=BASE + 2 * DAY)
        self.assertEqual(set(component), COMPONENT_KEYS)
        self.assertEqual(component['component_id'], 'cmp_' + f'{0:024x}')
        self.assertEqual(component['tenant_id'], TENANT_A)
        self.assertEqual(component['component_label'], 'Synthetic   API')
        self.assertEqual(component['current_status'], 'operational')
        self.assertEqual(component['current_since'], iso(BASE))
        self.assertIs(component['is_operational'], True)
        self.assertIs(component['is_degraded'], False)
        self.assertIs(component['is_outage'], False)
        self.assertIs(component['is_maintenance'], False)
        self.assertEqual(component['status_change_count'], 1)
        self.assertEqual(component['visible_change_count'], 1)
        self.assertEqual(component['registered_at'], iso(BASE + 2 * DAY))
        self.assertEqual(component['registered_by'], 'ops-admin')
        self.assertEqual(component['evaluated_at'], iso(BASE + 2 * DAY))
        self.assert_flags(component)

        changes = store.list_changes(
            TENANT_A, component['component_id'])
        self.assertEqual(len(changes), 1)
        self.assertEqual(set(changes[0]), CHANGE_KEYS)
        self.assertEqual(changes[0]['sequence'], 1)
        self.assertEqual(changes[0]['status'], 'operational')
        self.assertIsNone(changes[0]['previous_status'])
        self.assertEqual(changes[0]['changed_at'], iso(BASE))
        self.assertEqual(changes[0]['recorded_at'], iso(BASE + 2 * DAY))
        self.assertEqual(changes[0]['recorded_by'], 'ops-admin')
        self.assert_flags(changes[0])
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0]['action'], 'component_registered')
        self.assertEqual(events[0]['actor'], 'ops-admin')
        self.assertEqual(events[0]['at'], iso(BASE + 2 * DAY))
        self.assertEqual(events[0]['detail'], {
            'initial_status': 'operational',
            'changed_at': iso(BASE),
            'sequence': 1,
        })
        self.assert_flags(events[0])

        # Same normalized label is a conflict in same tenant; other tenant ok.
        for duplicate_label in ('  synthetic   api  ', 'SYNTHETIC API'):
            with self.assertRaises(
                    sc.StatusComponentConflictError) as caught:
                store.register_component(
                    TENANT_A, component_label=duplicate_label)
            self.assertEqual(str(caught.exception),
                             'Status component already exists')
        tenant_b = store.register_component(
            TENANT_B, component_label='  Synthetic   API  ',
            actor='b-admin')
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['component_label'], 'Synthetic   API')
        self.assertEqual(tenant_b['registered_by'], 'b-admin')
        explicit = store.register_component(
            TENANT_A, component_label='Synthetic Explicit',
            component_id=COMP_A)
        self.assertEqual(explicit['component_id'], COMP_A)
        with self.assertRaises(
                sc.StatusComponentConflictError) as caught:
            store.register_component(
                TENANT_A, component_label='Synthetic Duplicate Id',
                component_id=COMP_A)
        self.assertEqual(str(caught.exception),
                         'Status component already exists')
        other_explicit = store.register_component(
            TENANT_B, component_label='Synthetic Explicit',
            component_id=COMP_A)
        self.assertEqual(other_explicit['tenant_id'], TENANT_B)
        self.assertEqual(other_explicit['component_id'], COMP_A)
        self.assertIsNone(store.get_component(TENANT_C, COMP_A))
        self.assertEqual(store.list_components(TENANT_C)['items'], [])
        self.assertEqual(store.status_summary(TENANT_C)['total'], 0)

        # Actor redaction (secret/email/phone/URL) never leaks anywhere.
        for index, marker in enumerate((
                'token=' + SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                URL_FIXTURE)):
            redacted = store.register_component(
                TENANT_A, component_label=f'Synthetic Redacted {index}',
                actor=marker)
            self.assertEqual(redacted['registered_by'], sc.REDACTED)
            self.assertNotIn(marker, json.dumps(redacted))
        serialized = json.dumps([
            store.list_components(TENANT_A, limit=500),
            store.list_events(TENANT_A, limit=500),
        ], sort_keys=True)
        for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assertNotIn(marker, serialized)

        def safe_error(operation,
                       error_type=sc.StatusComponentError):
            with self.assertRaises(error_type) as caught:
                operation()
            text = str(caught.exception)
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker, text)
            return caught.exception

        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 't' * 201, ['tenant'],
                           'token=' + SECRET_MARKER):
            safe_error(lambda value=bad_tenant: store.register_component(
                value, component_label='Synthetic Bad Tenant'),
                sc.StatusComponentValidationError)
        error = safe_error(lambda: store.register_component(
            'token=' + SECRET_MARKER, component_label='Synthetic Bad Tenant'),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error),
                         'tenant_id must not contain secret or personal data')
        for bad_label, message in (
                (None, 'component_label must be a string'),
                (123, 'component_label must be a string'),
                ('', 'component_label must not be empty'),
                ('   ', 'component_label must not be empty'),
                ('bad\nlabel', 'component_label is invalid'),
                ('x' * 121,
                 'component_label must be at most 120 characters'),
                ('secret=' + SECRET_MARKER,
                 'component_label must not contain secret or personal data'),
                ('token=' + SECRET_MARKER,
                 'component_label must not contain secret or personal data'),
                (EMAIL_FIXTURE,
                 'component_label must not contain secret or personal data'),
                (PHONE_FIXTURE,
                 'component_label must not contain secret or personal data'),
                (URL_FIXTURE,
                 'component_label must not contain secret or personal data'),
        ):
            error = safe_error(lambda value=bad_label: store.register_component(
                TENANT_A, component_label=value),
                sc.StatusComponentValidationError)
            self.assertEqual(str(error), message)
        for bad_status in (None, 123, '', 'ok', 'OPERATIONAL', []):
            error = safe_error(lambda value=bad_status: store.register_component(
                TENANT_A, component_label='Synthetic Bad Status',
                initial_status=value), sc.StatusComponentValidationError)
            self.assertEqual(
                str(error),
                'status must be one of: operational, degraded, outage, '
                'maintenance')
        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            error = safe_error(lambda value=bad_actor: store.register_component(
                TENANT_A, component_label='Synthetic Bad Actor',
                actor=value), sc.StatusComponentValidationError)
            self.assertEqual(str(error), 'actor is invalid')
        for bad_id in ('', 'cmp_', 'cmp_123', 'CMP_' + 'a' * 24,
                       'chg_' + 'a' * 24, 'cmp_' + 'G' * 24,
                       'cmp_' + 'a' * 25, 123, []):
            error = safe_error(lambda value=bad_id: store.register_component(
                TENANT_A, component_label='Synthetic Bad Id',
                component_id=value), sc.StatusComponentValidationError)
            self.assertEqual(str(error), 'component_id is invalid')
        for bad_at in ('bad', datetime(2026, 12, 22), True, [],
                       SECRET_MARKER, '2026-12-22T00:00:00', 'x' * 100):
            error = safe_error(lambda value=bad_at: store.register_component(
                TENANT_A, component_label='Synthetic Bad At', at=value),
                sc.StatusComponentValidationError)
            self.assertEqual(str(error),
                             'at must be a timezone-aware timestamp')
        error = safe_error(lambda: store.register_component(
            TENANT_A, component_label='Synthetic Future Change',
            changed_at=BASE + 3 * DAY, at=BASE + 2 * DAY),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error),
                         'changed_at must not be after the current time')
        error = safe_error(lambda: store.register_component(
            TENANT_A, component_label='Synthetic Bad Change',
            changed_at='bad', at=BASE + 2 * DAY),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error),
                         'changed_at must be a timezone-aware timestamp')
        for extra in (
                {'email': EMAIL_FIXTURE}, {'send_email': True},
                {'status_page': True}, {'customer': SECRET_MARKER},
                {'token': SECRET_MARKER}, {'price': 10},
                {'notes': 'Synthetic note'}):
            error = safe_error(lambda extra=extra: store.register_component(
                TENANT_A, component_label='Synthetic Extra', **extra),
                sc.StatusComponentValidationError)
            self.assertEqual(str(error),
                             'Unsupported fields are not accepted')

    def test_status_change_history_current_status_and_summary(self):
        clock = FakeClock(BASE)
        store = self.make_store(now=clock, id_generator=DeterministicIds())
        component = store.register_component(
            TENANT_A, component_label='Synthetic Payments API',
            actor='ops')
        cid = component['component_id']
        changes = []
        for day, status, actor in (
                (1, 'degraded', 'ops-1'),
                (2, 'outage', 'ops-2'),
                (3, 'maintenance', 'ops-3'),
                (4, 'operational', 'ops-4')):
            clock.value = BASE + day * DAY
            change = store.record_status_change(
                TENANT_A, cid, status, actor=actor)
            self.assertEqual(set(change), CHANGE_KEYS)
            self.assertEqual(change['sequence'], day + 1)
            self.assertEqual(change['status'], status)
            changes.append(change)
        self.assertEqual(
            [change['previous_status'] for change in changes],
            ['operational', 'degraded', 'outage', 'maintenance'])
        self.assertEqual(changes[0]['changed_at'], iso(BASE + DAY))
        self.assertEqual(changes[0]['recorded_at'], iso(BASE + DAY))
        self.assertEqual(changes[0]['recorded_by'], 'ops-1')
        self.assertEqual(changes[0]['change_id'], 'chg_' + f'{1:024x}')
        self.assert_flags(changes[0])

        history = store.list_changes(TENANT_A, cid, limit=500)
        self.assertEqual(len(history), 5)
        self.assertEqual([row['sequence'] for row in history], [1, 2, 3, 4, 5])
        self.assertEqual(
            [row['status'] for row in history],
            ['operational', 'degraded', 'outage', 'maintenance',
             'operational'])
        self.assertEqual(store.list_status_changes(TENANT_A, cid, limit=500),
                         history)
        self.assertEqual(store.status_history(TENANT_A, cid, limit=500),
                         history)
        self.assertEqual(store.get_change(TENANT_A, changes[0]['change_id']),
                         changes[0])
        self.assertIsNone(store.get_change(TENANT_B, changes[0]['change_id']))
        self.assertEqual(
            store.list_changes(TENANT_C, cid), [])
        self.assertEqual(
            store.list_changes(TENANT_A, COMP_B), [])

        # Current status derived deterministically at explicit instants.
        expected = (
            (BASE, 'operational', BASE),
            (BASE + DAY - MICRO, 'operational', BASE),
            (BASE + DAY, 'degraded', BASE + DAY),
            (BASE + 2 * DAY, 'outage', BASE + 2 * DAY),
            (BASE + 3 * DAY, 'maintenance', BASE + 3 * DAY),
            (BASE + 4 * DAY, 'operational', BASE + 4 * DAY),
            (BASE + 5 * DAY, 'operational', BASE + 4 * DAY),
        )
        for at, status, since in expected:
            snapshot = store.get_component(TENANT_A, cid, at=at)
            self.assertEqual(snapshot['current_status'], status)
            self.assertEqual(snapshot['current_since'], iso(since))
            self.assertEqual(snapshot['evaluated_at'], iso(at))
            self.assertEqual(snapshot['status_change_count'], 5)
            self.assertEqual(
                snapshot['visible_change_count'],
                sum(1 for row in history
                    if datetime.fromisoformat(row['changed_at']) <= at))
            self.assertEqual(snapshot['is_operational'],
                             status == 'operational')
            self.assertEqual(snapshot['is_degraded'], status == 'degraded')
            self.assertEqual(snapshot['is_outage'], status == 'outage')
            self.assertEqual(snapshot['is_maintenance'],
                             status == 'maintenance')
            self.assert_flags(snapshot)
        before_first = store.get_component(
            TENANT_A, cid, at=BASE - MICRO)
        self.assertIsNone(before_first['current_status'])
        self.assertIsNone(before_first['current_since'])
        self.assertEqual(before_first['visible_change_count'], 0)
        self.assertEqual(before_first['status_change_count'], 5)
        self.assertIs(before_first['is_operational'], False)

        self.assertEqual(store.status_summary(TENANT_A, at=BASE + DAY), {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(BASE + DAY),
            'total': 1,
            'operational': 0,
            'degraded': 1,
            'outage': 0,
            'maintenance': 0,
            'unclassified': 0,
        })
        self.assertEqual(store.status_summary(TENANT_A, at=BASE + 4 * DAY)[
            'operational'], 1)
        self.assertEqual(store.status_summary(TENANT_A, at=BASE - MICRO)[
            'unclassified'], 1)
        self.assertEqual(store.status_summary(TENANT_B)['total'], 0)

        # Status filtering, list order, pagination and tenant isolation.
        second = store.register_component(
            TENANT_A, component_label='Synthetic Auth Service',
            at=BASE + 4 * DAY)
        other_tenant = store.register_component(
            TENANT_B, component_label='Synthetic Payments API',
            at=BASE + 4 * DAY)
        listed = store.list_components(TENANT_A, at=BASE + 4 * DAY)
        self.assertEqual(listed['count'], 2)
        self.assertEqual(listed['evaluated_at'], iso(BASE + 4 * DAY))
        self.assertEqual(
            [item['component_label'] for item in listed['items']],
            ['Synthetic Auth Service', 'Synthetic Payments API'])
        self.assertEqual(
            [item['component_id'] for item in listed['items']],
            [second['component_id'], cid])
        degraded = store.list_components(
            TENANT_A, status='degraded', at=BASE + 4 * DAY)
        self.assertEqual(degraded['count'], 0)
        operational = store.list_components(
            TENANT_A, status='operational', at=BASE + 4 * DAY)
        self.assertEqual(operational['count'], 2)
        outage = store.list_components(
            TENANT_A, status='outage', at=BASE + 2 * DAY)
        self.assertEqual(outage['count'], 1)
        self.assertEqual(outage['items'][0]['component_id'], cid)
        self.assertEqual(
            store.list_components(TENANT_B)['items'][0]['component_id'],
            other_tenant['component_id'])
        for offset in range(4):
            page = store.list_components(
                TENANT_A, limit=1, offset=offset, at=BASE + 4 * DAY)
            self.assertEqual(page['count'],
                             len(listed['items'][offset:offset + 1]))
            self.assertEqual(page['items'],
                             listed['items'][offset:offset + 1])

        # Error paths for changes/reads/history.
        def safe_error(operation,
                       error_type=sc.StatusComponentError):
            with self.assertRaises(error_type) as caught:
                operation()
            text = str(caught.exception)
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker, text)
            return caught.exception

        error = safe_error(lambda: store.record_status_change(
            TENANT_A, cid, 'degraded', changed_at=BASE + 4 * DAY,
            at=BASE + 4 * DAY), sc.StatusComponentValidationError)
        self.assertEqual(str(error),
                         'changed_at must be after the latest change')
        error = safe_error(lambda: store.record_status_change(
            TENANT_A, cid, 'degraded', changed_at=BASE + 5 * DAY,
            at=BASE + 4 * DAY), sc.StatusComponentValidationError)
        self.assertEqual(str(error),
                         'changed_at must not be after the current time')
        error = safe_error(lambda: store.record_status_change(
            TENANT_A, cid, 'degraded', changed_at='bad',
            at=BASE + 5 * DAY), sc.StatusComponentValidationError)
        self.assertEqual(str(error),
                         'changed_at must be a timezone-aware timestamp')
        error = safe_error(lambda: store.record_status_change(
            TENANT_A, COMP_B, 'degraded', at=BASE + 5 * DAY),
            sc.StatusComponentNotFoundError)
        self.assertEqual(str(error), 'Status component not found')
        error = safe_error(lambda: store.record_status_change(
            TENANT_B, cid, 'degraded', at=BASE + 5 * DAY),
            sc.StatusComponentNotFoundError)
        self.assertEqual(str(error), 'Status component not found')
        for bad_status in (None, 123, '', 'ok', 'UP', []):
            error = safe_error(lambda value=bad_status: store.record_status_change(
                TENANT_A, cid, value, changed_at=BASE + 5 * DAY,
                at=BASE + 5 * DAY), sc.StatusComponentValidationError)
            self.assertEqual(
                str(error),
                'status must be one of: operational, degraded, outage, '
                'maintenance')
        for bad_actor in ('', 'bad\x00actor', 123, ['ops'], 'a' * 255):
            error = safe_error(lambda value=bad_actor: store.record_status_change(
                TENANT_A, cid, 'degraded', changed_at=BASE + 5 * DAY,
                at=BASE + 5 * DAY, actor=value),
                sc.StatusComponentValidationError)
            self.assertEqual(str(error), 'actor is invalid')
        for bad_change_id in ('', 'chg_', 'chg_123', 'CHG_' + 'a' * 24,
                              'cmp_' + 'a' * 24, 'chg_' + 'G' * 24,
                              'chg_' + 'a' * 25, 123, []):
            error = safe_error(lambda value=bad_change_id:
                               store.record_status_change(
                                   TENANT_A, cid, 'degraded',
                                   changed_at=BASE + 5 * DAY,
                                   at=BASE + 5 * DAY, change_id=value),
                               sc.StatusComponentValidationError)
            self.assertEqual(str(error), 'change_id is invalid')
        error = safe_error(lambda: store.record_status_change(
            TENANT_A, cid, 'degraded', changed_at=BASE + 5 * DAY,
            at=BASE + 5 * DAY, customer=SECRET_MARKER),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error), 'Unsupported fields are not accepted')
        error = safe_error(lambda: store.record_status_change(
            TENANT_A, 'bad', 'degraded', at=BASE + 5 * DAY),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error), 'component_id is invalid')
        for call in (
                lambda: store.get_component(TENANT_A, 'bad'),
                lambda: store.list_changes(TENANT_A, 'bad'),
                lambda: store.list_events(TENANT_A, component_id='bad'),
        ):
            safe_error(call, sc.StatusComponentValidationError)
        for kwargs, message in (
                ({'limit': 0}, 'limit must be an integer from 1 to 500'),
                ({'limit': 501}, 'limit must be an integer from 1 to 500'),
                ({'offset': -1},
                 'offset must be an integer from 0 to 100000'),
                ({'offset': 100001},
                 'offset must be an integer from 0 to 100000'),
                ({'offset': True},
                 'offset must be an integer from 0 to 100000'),
        ):
            for call in (
                    lambda kwargs=kwargs: store.list_components(
                        TENANT_A, **kwargs),
                    lambda kwargs=kwargs: store.list_changes(
                        TENANT_A, cid, **kwargs),
                    lambda kwargs=kwargs: store.list_events(
                        TENANT_A, **kwargs),
            ):
                error = safe_error(call, sc.StatusComponentValidationError)
                self.assertEqual(str(error), message)
        error = safe_error(lambda: store.list_components(
            TENANT_A, status='ok'), sc.StatusComponentValidationError)
        self.assertEqual(
            str(error),
            'status must be one of: operational, degraded, outage, maintenance')
        error = safe_error(lambda: store.list_events(
            TENANT_A, action='deleted'), sc.StatusComponentValidationError)
        self.assertEqual(
            str(error),
            'action must be one of: component_registered, status_changed')
        events = store.list_events(TENANT_A, limit=500)
        self.assertEqual(len(events), 6)
        self.assertEqual(
            [row['event_id'] for row in events], [1, 2, 3, 4, 5, 6])
        self.assertEqual(
            [row['action'] for row in events[:5]],
            ['component_registered'] + ['status_changed'] * 4)
        self.assertEqual(events[-1]['action'], 'component_registered')
        self.assertEqual(store.list_audit(TENANT_A, limit=500), events)
        self.assertEqual(store.event_history(TENANT_A, limit=500), events)
        self.assertEqual(
            [row['event_id'] for row in store.list_events(
                TENANT_A, component_id=cid, limit=500)], [1, 2, 3, 4, 5])
        self.assertEqual(
            [row['event_id'] for row in store.list_events(
                TENANT_A, action='status_changed', limit=500)],
            [2, 3, 4, 5])
        self.assertEqual(
            [row['event_id'] for row in store.list_events(
                TENANT_A, limit=2, offset=2)], [3, 4])
        self.assertEqual(store.list_events(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.list_events(TENANT_C), [])
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in events))

        # Clock formats and invalid clock/at.
        clock.value = BASE + 4 * DAY
        at_day4 = store.get_component(TENANT_A, cid, at=BASE + 4 * DAY)
        self.assertEqual(store.get_component(TENANT_A, cid), at_day4)
        plus8 = timezone(timedelta(hours=8))
        self.assertEqual(store.get_component(
            TENANT_A, cid, at=(BASE + 4 * DAY).astimezone(plus8)), at_day4)
        self.assertEqual(store.get_component(
            TENANT_A, cid, at=iso(BASE + 4 * DAY)), at_day4)
        self.assertEqual(store.get_component(
            TENANT_A, cid, at=(BASE + 4 * DAY).timestamp()), at_day4)
        for bad_clock in (math.nan, math.inf, -math.inf, True, False,
                          'bad', None, [], datetime(2026, 12, 22)):
            bad_store = self.make_store(now=FakeClock(bad_clock))
            error = safe_error(lambda s=bad_store: s.get_component(
                TENANT_A, cid), sc.StatusComponentValidationError)
            self.assertEqual(
                str(error), 'Status component registry clock is invalid')
        error = safe_error(lambda: store.get_component(
            TENANT_A, cid, at=datetime(2026, 12, 22)),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error),
                         'at must be a timezone-aware timestamp')


class UptimeRollupTests(BaseCase):
    def make_timeline(self):
        store = self.make_store(
            now=FakeClock(BASE + 5 * DAY),
            id_generator=DeterministicIds())
        component = store.register_component(
            TENANT_A, component_label='Synthetic Core API',
            initial_status='operational', changed_at=BASE,
            at=BASE + 5 * DAY, actor='ops')
        cid = component['component_id']
        for day, status in ((1, 'degraded'), (2, 'outage'),
                            (3, 'maintenance'), (4, 'operational')):
            store.record_status_change(
                TENANT_A, cid, status, changed_at=BASE + day * DAY,
                at=BASE + 5 * DAY, actor=f'ops-{day}')
        return store, cid

    def test_uptime_window_composition_exact_segments_and_errors(self):
        store, cid = self.make_timeline()
        rollup = store.uptime_window(
            TENANT_A, cid, period_start=BASE, period_end=BASE + 5 * DAY,
            at=BASE + 5 * DAY)
        self.assertEqual(set(rollup), ROLLUP_KEYS)
        self.assertEqual(rollup['tenant_id'], TENANT_A)
        self.assertEqual(rollup['component_id'], cid)
        self.assertEqual(rollup['component_label'], 'Synthetic Core API')
        self.assertEqual(rollup['period_start'], iso(BASE))
        self.assertEqual(rollup['period_end'], iso(BASE + 5 * DAY))
        self.assertEqual(rollup['evaluated_at'], iso(BASE + 5 * DAY))
        self.assertEqual(rollup['period_microseconds'], 5 * DAY_US)
        self.assertEqual(rollup['known_microseconds'], 5 * DAY_US)
        self.assertEqual(rollup['unclassified_microseconds'], 0)
        self.assertEqual(rollup['uptime_microseconds'], 2 * DAY_US)
        self.assertEqual(rollup['downtime_microseconds'], 3 * DAY_US)
        self.assertEqual(rollup['uptime_percent'], 40.0)
        self.assertEqual(rollup['uptime_ratio'], 0.4)
        self.assertEqual(rollup['status_microseconds'], {
            'operational': 2 * DAY_US,
            'degraded': DAY_US,
            'outage': DAY_US,
            'maintenance': DAY_US,
            'unclassified': 0,
        })
        self.assertEqual(
            [segment['status'] for segment in rollup['status_segments']],
            ['operational', 'degraded', 'outage', 'maintenance',
             'operational'])
        self.assertEqual(
            [segment['duration_microseconds']
             for segment in rollup['status_segments']],
            [DAY_US, DAY_US, DAY_US, DAY_US, DAY_US])
        self.assertEqual(rollup['status_segments'][0]['start'], iso(BASE))
        self.assertEqual(rollup['status_segments'][0]['end'],
                         iso(BASE + DAY))
        self.assertEqual(rollup['availability_basis'],
                         'synthetic_status_history_operational_is_uptime')
        self.assertIn('pilot_availability.evaluate_availability',
                      rollup['composition'])
        report = rollup['availability_report']
        self.assertEqual(report['tenant_id'], TENANT_A)
        self.assertEqual(report['format'],
                         'atlasiq-pilot-availability-report')
        self.assertEqual(report['version'], 1)
        self.assertEqual(report['period_microseconds'], 5 * DAY_US)
        self.assertEqual(report['uptime_microseconds'], 2 * DAY_US)
        self.assertEqual(report['downtime_microseconds'], 3 * DAY_US)
        self.assertEqual(report['availability_percent'], 40.0)
        self.assertEqual(report['availability_ratio'], 0.4)
        self.assertEqual(report['window_summary']
                         ['incident_downtime_microseconds'], 3 * DAY_US)
        self.assertEqual(report['window_summary']
                         ['uncovered_microseconds'], 0)
        self.assertEqual(rollup['availability_report'], report)
        self.assert_flags(rollup)
        self.assertEqual(
            store.component_uptime_window(
                TENANT_A, cid, period_start=BASE,
                period_end=BASE + 5 * DAY, at=BASE + 5 * DAY),
            rollup)
        # Default period_end equals evaluation instant.
        self.assertEqual(
            store.uptime_window(TENANT_A, cid, period_start=BASE),
            rollup)
        # Explicit aware +8 / ISO at produce the same UTC rollup.
        plus8 = timezone(timedelta(hours=8))
        self.assertEqual(
            store.uptime_window(
                TENANT_A, cid, period_start=BASE,
                at=(BASE + 5 * DAY).astimezone(plus8)), rollup)
        self.assertEqual(
            store.uptime_window(
                TENANT_A, cid, period_start=BASE,
                at=iso(BASE + 5 * DAY)), rollup)

        # Sub-window: degraded for 1 day then outage for 1 day -> 0% uptime.
        degraded_outage = store.uptime_window(
            TENANT_A, cid, period_start=BASE + DAY,
            period_end=BASE + 3 * DAY, at=BASE + 5 * DAY)
        self.assertEqual(degraded_outage['uptime_microseconds'], 0)
        self.assertEqual(degraded_outage['downtime_microseconds'],
                         2 * DAY_US)
        self.assertEqual(degraded_outage['uptime_percent'], 0.0)
        self.assertEqual(degraded_outage['uptime_ratio'], 0.0)
        self.assertEqual(
            [seg['status']
             for seg in degraded_outage['status_segments']],
            ['degraded', 'outage'])

        # Operational-only window.
        operational_only = store.uptime_window(
            TENANT_A, cid, period_start=BASE + 4 * DAY,
            period_end=BASE + 5 * DAY, at=BASE + 5 * DAY)
        self.assertEqual(operational_only['uptime_microseconds'], DAY_US)
        self.assertEqual(operational_only['uptime_percent'], 100.0)
        self.assertEqual(operational_only['uptime_ratio'], 1.0)

        # History starts after period_start -> unclassified before first change.
        late = store.register_component(
            TENANT_A, component_label='Synthetic Late History',
            initial_status='operational', changed_at=BASE + DAY,
            at=BASE + 5 * DAY)
        late_id = late['component_id']
        store.record_status_change(
            TENANT_A, late_id, 'outage', changed_at=BASE + 3 * DAY,
            at=BASE + 5 * DAY)
        late_rollup = store.uptime_window(
            TENANT_A, late_id, period_start=BASE,
            period_end=BASE + 5 * DAY, at=BASE + 5 * DAY)
        self.assertEqual(late_rollup['period_microseconds'], 5 * DAY_US)
        self.assertEqual(late_rollup['known_microseconds'], 4 * DAY_US)
        self.assertEqual(late_rollup['unclassified_microseconds'], DAY_US)
        self.assertEqual(late_rollup['uptime_microseconds'], 2 * DAY_US)
        self.assertEqual(late_rollup['downtime_microseconds'], 3 * DAY_US)
        self.assertEqual(late_rollup['uptime_percent'], 40.0)
        self.assertEqual(late_rollup['status_microseconds'], {
            'operational': 2 * DAY_US,
            'degraded': 0,
            'outage': 2 * DAY_US,
            'maintenance': 0,
            'unclassified': DAY_US,
        })
        self.assertEqual(
            [seg['status'] for seg in late_rollup['status_segments']],
            ['operational', 'outage'])
        self.assertEqual(late_rollup['availability_report']
                         ['window_summary']['uncovered_microseconds'], DAY_US)
        self.assert_flags(late_rollup)

        def safe_error(operation,
                       error_type=sc.StatusComponentError):
            with self.assertRaises(error_type) as caught:
                operation()
            text = str(caught.exception)
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker, text)
            return caught.exception

        error = safe_error(lambda: store.uptime_window(
            TENANT_A, COMP_B, period_start=BASE, at=BASE + 5 * DAY),
            sc.StatusComponentNotFoundError)
        self.assertEqual(str(error), 'Status component not found')
        error = safe_error(lambda: store.uptime_window(
            TENANT_B, cid, period_start=BASE, at=BASE + 5 * DAY),
            sc.StatusComponentNotFoundError)
        self.assertEqual(str(error), 'Status component not found')
        error = safe_error(lambda: store.uptime_window(
            TENANT_A, cid, period_start=BASE + 5 * DAY,
            period_end=BASE + 5 * DAY, at=BASE + 5 * DAY),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error), 'period_end must be after period_start')
        error = safe_error(lambda: store.uptime_window(
            TENANT_A, cid, period_start=BASE, period_end=BASE + 6 * DAY,
            at=BASE + 5 * DAY), sc.StatusComponentValidationError)
        self.assertEqual(str(error),
                         'period_end must not be after the evaluation time')
        for label, value in (
                ('period_start', None), ('period_start', 'bad'),
                ('period_start', datetime(2026, 12, 22)),
                ('period_start', True),
                ('period_end', 'bad'),
                ('period_end', datetime(2026, 12, 22)),
                ('period_end', []),
        ):
            kwargs = {'period_start': BASE, 'period_end': BASE + DAY}
            kwargs[label] = value
            error = safe_error(lambda kwargs=kwargs: store.uptime_window(
                TENANT_A, cid, at=BASE + 5 * DAY, **kwargs),
                sc.StatusComponentValidationError)
            self.assertEqual(str(error),
                             label + ' must be a timezone-aware timestamp')
        error = safe_error(lambda: store.uptime_window(
            TENANT_A, cid, period_start=BASE, at='bad'),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error), 'at must be a timezone-aware timestamp')
        error = safe_error(lambda: store.uptime_window(
            TENANT_A, 'bad', period_start=BASE, at=BASE + 5 * DAY),
            sc.StatusComponentValidationError)
        self.assertEqual(str(error), 'component_id is invalid')

    def test_tenant_uptime_rollup_aggregates_and_empty_tenant(self):
        store, cid = self.make_timeline()
        second = store.register_component(
            TENANT_A, component_label='Synthetic Edge',
            initial_status='operational', changed_at=BASE + DAY,
            at=BASE + 5 * DAY)
        store.record_status_change(
            TENANT_A, second['component_id'], 'outage',
            changed_at=BASE + 3 * DAY, at=BASE + 5 * DAY)
        tenant_b = store.register_component(
            TENANT_B, component_label='Synthetic Core API',
            initial_status='operational', changed_at=BASE,
            at=BASE + 5 * DAY)
        rollup = store.uptime_rollup(
            TENANT_A, period_start=BASE, period_end=BASE + 5 * DAY,
            at=BASE + 5 * DAY)
        self.assertEqual(rollup['tenant_id'], TENANT_A)
        self.assertEqual(rollup['period_start'], iso(BASE))
        self.assertEqual(rollup['period_end'], iso(BASE + 5 * DAY))
        self.assertEqual(rollup['evaluated_at'], iso(BASE + 5 * DAY))
        self.assertEqual(rollup['component_count'], 2)
        self.assertEqual(
            [item['component_id'] for item in rollup['items']],
            [cid, second['component_id']])
        self.assertEqual(rollup['aggregate_period_microseconds'],
                         10 * DAY_US)
        self.assertEqual(rollup['aggregate_uptime_microseconds'],
                         4 * DAY_US)
        self.assertEqual(rollup['aggregate_downtime_microseconds'],
                         6 * DAY_US)
        self.assertEqual(rollup['aggregate_uptime_percent'], 40.0)
        self.assertEqual(rollup['aggregate_uptime_ratio'], 0.4)
        self.assertEqual(rollup['aggregate_status_microseconds'], {
            'operational': 4 * DAY_US,
            'degraded': DAY_US,
            'outage': 3 * DAY_US,
            'maintenance': DAY_US,
            'unclassified': DAY_US,
        })
        self.assertEqual(rollup['items'][0]['uptime_microseconds'],
                         2 * DAY_US)
        self.assertEqual(rollup['items'][1]['uptime_microseconds'],
                         2 * DAY_US)
        self.assertEqual(rollup['items'][1]['status_microseconds'], {
            'operational': 2 * DAY_US,
            'degraded': 0,
            'outage': 2 * DAY_US,
            'maintenance': 0,
            'unclassified': DAY_US,
        })
        self.assertEqual(rollup['availability_basis'],
                         'synthetic_status_history_operational_is_uptime')
        self.assertIn('pilot_availability.evaluate_availability',
                      rollup['composition'])
        self.assert_flags(rollup)
        self.assertEqual(
            store.tenant_uptime_rollup(
                TENANT_A, period_start=BASE, period_end=BASE + 5 * DAY,
                at=BASE + 5 * DAY),
            rollup)

        tenant_b_rollup = store.uptime_rollup(
            TENANT_B, period_start=BASE, at=BASE + 5 * DAY)
        self.assertEqual(tenant_b_rollup['component_count'], 1)
        self.assertEqual(tenant_b_rollup['items'][0]['component_id'],
                         tenant_b['component_id'])
        self.assertEqual(tenant_b_rollup['items'][0]['uptime_percent'],
                         100.0)
        self.assertEqual(tenant_b_rollup['aggregate_uptime_microseconds'],
                         5 * DAY_US)

        empty = store.uptime_rollup(
            TENANT_C, period_start=BASE, period_end=BASE + 5 * DAY,
            at=BASE + 5 * DAY)
        self.assertEqual(empty['component_count'], 0)
        self.assertEqual(empty['items'], [])
        self.assertEqual(empty['aggregate_period_microseconds'], 0)
        self.assertEqual(empty['aggregate_uptime_microseconds'], 0)
        self.assertEqual(empty['aggregate_downtime_microseconds'], 0)
        self.assertIsNone(empty['aggregate_uptime_percent'])
        self.assertIsNone(empty['aggregate_uptime_ratio'])
        self.assertEqual(empty['aggregate_status_microseconds'], {
            'operational': 0, 'degraded': 0, 'outage': 0,
            'maintenance': 0, 'unclassified': 0,
        })
        self.assert_flags(empty)


class CapsAndPersistenceTests(BaseCase):
    def test_caps_transactional_tenant_independence_and_conflicts(self):
        store = self.make_store(max_components_per_tenant=1)
        first = store.register_component(
            TENANT_A, component_label='Synthetic One')
        with self.assertRaises(sc.StatusComponentLimitError) as caught:
            store.register_component(
                TENANT_A, component_label='Synthetic Two')
        self.assertEqual(str(caught.exception),
                         'Status component limit reached for this tenant')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(store.status_summary(TENANT_A)['total'], 1)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)
        tenant_b = store.register_component(
            TENANT_B, component_label='Synthetic One')
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(
            store.get_component(TENANT_A, first['component_id'])['component_id'],
            first['component_id'])

        change_cap = self.make_store(max_changes_per_component=2)
        comp = change_cap.register_component(
            TENANT_A, component_label='Synthetic Change Cap',
            at=BASE, changed_at=BASE)
        cid = comp['component_id']
        change_cap.record_status_change(
            TENANT_A, cid, 'degraded', changed_at=BASE + DAY,
            at=BASE + DAY)
        with self.assertRaises(sc.StatusComponentLimitError) as caught:
            change_cap.record_status_change(
                TENANT_A, cid, 'outage', changed_at=BASE + 2 * DAY,
                at=BASE + 2 * DAY)
        self.assertEqual(str(caught.exception),
                         'Status change limit reached for this component')
        self.assertEqual(len(change_cap.list_changes(TENANT_A, cid)), 2)
        self.assertEqual(len(change_cap.list_events(TENANT_A)), 2)
        self.assertEqual(
            change_cap.get_component(TENANT_A, cid)['current_status'],
            'degraded')

        event_cap = self.make_store(max_events_per_tenant=2)
        c2 = event_cap.register_component(
            TENANT_A, component_label='Synthetic Event Cap',
            at=BASE, changed_at=BASE)
        cid2 = c2['component_id']
        event_cap.record_status_change(
            TENANT_A, cid2, 'degraded', changed_at=BASE + DAY,
            at=BASE + DAY)
        with self.assertRaises(sc.StatusComponentLimitError) as caught:
            event_cap.record_status_change(
                TENANT_A, cid2, 'outage', changed_at=BASE + 2 * DAY,
                at=BASE + 2 * DAY)
        self.assertEqual(
            str(caught.exception),
            'Status component event limit reached for this tenant')
        self.assertEqual(len(event_cap.list_changes(TENANT_A, cid2)), 2)
        self.assertEqual(len(event_cap.list_events(TENANT_A)), 2)
        # New component registration also respects event cap.
        with self.assertRaises(sc.StatusComponentLimitError) as caught:
            event_cap.register_component(
                TENANT_A, component_label='Synthetic Third')
        self.assertEqual(
            str(caught.exception),
            'Status component event limit reached for this tenant')
        self.assertEqual(event_cap.status_summary(TENANT_A)['total'], 1)

        # Explicit duplicate change id leaves no extra change/event.
        roomy = self.make_store()
        c3 = roomy.register_component(
            TENANT_A, component_label='Synthetic Conflict',
            at=BASE, changed_at=BASE)
        cid3 = c3['component_id']
        roomy.record_status_change(
            TENANT_A, cid3, 'maintenance', changed_at=BASE + HOUR,
            at=BASE + HOUR, change_id=CHANGE_A)
        with self.assertRaises(sc.StatusComponentConflictError) as caught:
            roomy.record_status_change(
                TENANT_A, cid3, 'outage', changed_at=BASE + 2 * HOUR,
                at=BASE + 2 * HOUR, change_id=CHANGE_A)
        self.assertEqual(str(caught.exception),
                         'Status change already exists')
        self.assertEqual(len(roomy.list_changes(TENANT_A, cid3)), 2)
        self.assertEqual(len(roomy.list_events(TENANT_A)), 2)

    def test_persistence_perms_schema_raw_bytes_triggers_reopen(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-status' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = sc.PilotStatusComponentRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            component = store.register_component(
                TENANT_A, component_label='Synthetic Persisted API',
                actor='ops-admin')
            cid = component['component_id']
            clock.value = BASE + DAY
            store.record_status_change(
                TENANT_A, cid, 'degraded', actor='token=' + SECRET_MARKER)
            clock.value = BASE + 2 * DAY
            store.record_status_change(
                TENANT_A, cid, 'outage', actor=EMAIL_FIXTURE)
            clock.value = BASE + 3 * DAY
            store.record_status_change(
                TENANT_A, cid, 'maintenance', actor=PHONE_FIXTURE)
            clock.value = BASE + 4 * DAY
            store.record_status_change(
                TENANT_A, cid, 'operational', actor=URL_FIXTURE)
            changes = store.list_changes(TENANT_A, cid, limit=500)
            events = store.list_events(TENANT_A, limit=500)
            self.assertEqual(len(changes), 5)
            self.assertEqual(len(events), 5)
            self.assertEqual(
                [row['recorded_by'] for row in changes[1:]],
                [sc.REDACTED] * 4)
            self.assertEqual(
                [row['actor'] for row in events[1:]],
                [sc.REDACTED] * 4)
            self.assertEqual(changes[1]['changed_at'], iso(BASE + DAY))
            self.assertEqual(changes[4]['changed_at'], iso(BASE + 4 * DAY))
            expected_component = store.get_component(TENANT_A, cid)
            self.assertEqual(expected_component['current_status'],
                             'operational')
            rollup = store.uptime_window(
                TENANT_A, cid, period_start=BASE,
                period_end=BASE + 4 * DAY, at=BASE + 4 * DAY)

            columns = set()
            for table in (sc.COMPONENTS_TABLE, sc.CHANGES_TABLE,
                          sc.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            expected_columns = {
                'tenant_id', 'component_id', 'component_label',
                'component_key', 'registered_at', 'registered_by',
                'sequence', 'change_id', 'status', 'previous_status',
                'changed_at', 'recorded_at', 'recorded_by', 'event_id',
                'action', 'actor', 'at', 'detail',
            }
            self.assertEqual(columns, expected_columns)
            self.assertEqual(len(columns), 18)
            for forbidden in (
                    'email', 'phone', 'password', 'token', 'secret',
                    'customer', 'contact', 'price', 'cost', 'currency',
                    'notes', 'notification', 'uptime_claim', 'status_page',
                    'mail'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            raw_bytes = path.read_bytes()
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker.encode('utf-8'), raw_bytes)

            # Retention/append-only triggers reject every tamper attempt.
            for sql, params in (
                    ('UPDATE pilot_status_components SET component_label=? '
                     'WHERE tenant_id=? AND component_id=?',
                     ('tampered', TENANT_A, cid)),
                    ('DELETE FROM pilot_status_components '
                     'WHERE tenant_id=? AND component_id=?',
                     (TENANT_A, cid)),
                    ('UPDATE pilot_status_component_changes SET status=? '
                     'WHERE tenant_id=? AND change_id=?',
                     ('degraded', TENANT_A, changes[0]['change_id'])),
                    ('DELETE FROM pilot_status_component_changes '
                     'WHERE tenant_id=? AND change_id=?',
                     (TENANT_A, changes[0]['change_id'])),
                    ('UPDATE pilot_status_component_events SET actor=? '
                     'WHERE event_id=?', ('tampered', events[0]['event_id'])),
                    ('DELETE FROM pilot_status_component_events '
                     'WHERE event_id=?', (events[0]['event_id'],)),
            ):
                with self.assertRaises(sqlite3.Error):
                    store._db.execute(sql, params)
                store._db.rollback()
            self.assertEqual(store.get_component(TENANT_A, cid),
                             expected_component)
            self.assertEqual(store.list_changes(TENANT_A, cid, limit=500),
                             changes)
            self.assertEqual(store.list_events(TENANT_A, limit=500),
                             events)
            self.assertEqual(
                store.uptime_window(
                    TENANT_A, cid, period_start=BASE,
                    period_end=BASE + 4 * DAY, at=BASE + 4 * DAY),
                rollup)

            store.close()
            store.close()
            reopened = sc.PilotStatusComponentRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_component(TENANT_A, cid),
                             expected_component)
            self.assertEqual(reopened.list_changes(TENANT_A, cid, limit=500),
                             changes)
            self.assertEqual(reopened.list_events(TENANT_A, limit=500),
                             events)
            self.assertEqual(
                reopened.uptime_window(
                    TENANT_A, cid, period_start=BASE,
                    period_end=BASE + 4 * DAY, at=BASE + 4 * DAY),
                rollup)
            reopened.close()
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            final_bytes = path.read_bytes()
            for marker in (SECRET_MARKER, EMAIL_FIXTURE, PHONE_FIXTURE,
                           URL_FIXTURE):
                self.assertNotIn(marker.encode('utf-8'), final_bytes)


class HygieneTests(BaseCase):
    def test_import_ast_no_network_notifications_and_honesty_hygiene(self):
        source = Path(sc.__file__).read_text(encoding='utf-8')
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
            'pilot_availability', 'tenant_auth',
        }, imported)
        self.assertIn('pilot_availability', imported)
        self.assertTrue(imported.isdisjoint({
            'urllib', 'requests', 'http', 'socket', 'smtplib', 'subprocess',
            'ftplib', 'ssl', 'asyncio', 'aiohttp', 'httpx', 'email', 'os',
            'shutil', 'pickle', 'marshal', 'ctypes',
            'pilot_integration_health', 'pilot_fuel_forecast',
            'pilot_availability_store',
        }), imported)
        for forbidden_call in (
                'urlopen', 'requests.', 'smtplib', 'subprocess', 'socket.',
                'os.system', 'os.popen', 'eval(', 'exec(',
                'send_email', 'send_notification', 'smtp'):
            self.assertNotIn(forbidden_call, source)
        for doc_marker in (
                'NOT YET READY FOR PILOTS', 'A325', 'A333',
                'pilot_availability.py', 'pilot_integration_health.py',
                'public_status_page=False', 'real_uptime_claim=False',
                'notification_sent=False', 'email_sent=False',
                'external_calls=0', 'record_source=\'caller_supplied_synthetic\'',
                'evaluate_availability'):
            self.assertIn(doc_marker, source if doc_marker ==
                          'evaluate_availability' else sc.__doc__)
        for source_marker in (
                "'public_status_page': False",
                "'real_uptime_claim': False",
                "'notification_sent': False",
                "'email_sent': False",
                "'external_calls': 0",
                "'record_source': RECORD_SOURCE",
                'evaluate_availability('):
            self.assertIn(source_marker, source)

        store = self.make_store()
        created = store.register_component(
            TENANT_A, component_label='Synthetic Hygiene',
            at=BASE, changed_at=BASE)
        self.assert_flags(created)
        record = store.record_status_change(
            TENANT_A, created['component_id'], 'degraded',
            changed_at=BASE + 4 * DAY, at=BASE + 5 * DAY)
        self.assert_flags(record)
        events = store.list_events(TENANT_A)
        for event in events:
            self.assert_flags(event)
        rollup = store.uptime_window(
            TENANT_A, created['component_id'], period_start=BASE,
            period_end=BASE + 5 * DAY, at=BASE + 5 * DAY)
        self.assert_flags(rollup)
        self.assertEqual(rollup['availability_report']['uptime_microseconds'],
                         4 * DAY_US)
        self.assertEqual(rollup['uptime_percent'], 80.0)
        self.assertEqual(rollup['downtime_microseconds'], DAY_US)
        self.assertEqual(rollup['status_microseconds']['unclassified'], 0)
        self.assertNotIn('public status page', json.dumps(
            rollup, sort_keys=True).lower())


if __name__ == '__main__':
    unittest.main()
