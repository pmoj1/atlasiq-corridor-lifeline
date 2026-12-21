"""A364 deterministic synthetic tests for pilot tenant fuel-batch registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real suppliers,
customers, prices, fuel-quality certifications, network, email, provider,
deployment, secrets or package calls. Covers tenant-scoped fuel batch records
(batch label, fuel-grade allowlist, supplier label, integer received litres,
received date, pending/passed/failed/quarantined quality lifecycle with
illegal-transition errors), remaining-litre drawdown never below zero, strict
tenant isolation, injected clock/explicit at, append-only audit history,
bounded counts/queries, secret-free non-echoing errors, private persistence/
reopen, concurrency, and import/schema/commercial hygiene.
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

from corridor_lifeline import pilot_fuel_batches as batches

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
HOUR = timedelta(hours=1)
SECRET_MARKER = 'SYNTHETIC-A364-SECRET-MARKER-58'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
BAT_A = 'bat_' + 'a' * 24
BAT_B = 'bat_' + 'b' * 24
BAT_C = 'bat_' + 'c' * 24
GRADE_A = batches.EXAMPLE_FUEL_GRADE_ALLOWLIST[0]
GRADE_B = batches.EXAMPLE_FUEL_GRADE_ALLOWLIST[1]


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


def batch_payload(**overrides):
    value = {
        'batch_label': 'Synthetic Batch A',
        'fuel_grade': GRADE_A,
        'supplier_label': 'Synthetic Supplier A',
        'received_litres': 100,
        'received_date': '2026-12-25',
    }
    value.update(overrides)
    return value


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_context_allowlist_bounds(self):
        self.assertEqual(batches.BATCH_ID_PREFIX, 'bat_')
        self.assertEqual(batches.QUALITY_STATUSES, (
            'pending', 'passed', 'failed', 'quarantined'))
        self.assertEqual(batches.EVENT_ACTIONS, (
            'created', 'quality_changed', 'drawn_down'))
        self.assertEqual(batches.EXAMPLE_FUEL_GRADE_ALLOWLIST, (
            'example-grade-alpha', 'example-grade-beta',
            'example-grade-gamma'))
        self.assertEqual(batches.DEFAULT_MAX_BATCHES_PER_TENANT, 500)
        self.assertEqual(batches.HARD_MAX_BATCHES_PER_TENANT, 1000)
        self.assertEqual(batches.MAX_LITRES, 1_000_000_000)
        self.assertIn('example-only-not-a-fuel-certification',
                      batches.EXAMPLE_ALLOWLIST_LABEL)
        self.assertIn('Synthetic example', batches.EXAMPLE_ALLOWLIST_NOTICE)
        self.assertIn('Caller-configured', batches.CUSTOM_ALLOWLIST_NOTICE)
        self.assertIs(batches.FuelBatchRegistry,
                      batches.PilotFuelBatchStore)
        self.assertIs(batches.PilotFuelBatchRegistry,
                      batches.PilotFuelBatchStore)

        store = batches.PilotFuelBatchStore(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(store.close)
        self.assertEqual(store.allowed_fuel_grades,
                         tuple(sorted(batches.EXAMPLE_FUEL_GRADE_ALLOWLIST)))
        self.assertTrue(store.allowlist_is_example)
        self.assertEqual(store.allowlist_label,
                         batches.EXAMPLE_ALLOWLIST_LABEL)
        self.assertEqual(store.allowlist_notice,
                         batches.EXAMPLE_ALLOWLIST_NOTICE)

        custom = batches.PilotFuelBatchStore(
            ':memory:', now=FakeClock(BASE),
            allowed_fuel_grades=['Diesel', 'marine_diesel'],
            allowlist_label='synthetic-test-grades')
        self.addCleanup(custom.close)
        self.assertEqual(custom.allowed_fuel_grades,
                         ('diesel', 'marine_diesel'))
        self.assertFalse(custom.allowlist_is_example)
        self.assertEqual(custom.allowlist_label, 'synthetic-test-grades')
        self.assertEqual(custom.allowlist_notice,
                         batches.CUSTOM_ALLOWLIST_NOTICE)
        with self.assertRaises(
                batches.FuelBatchGradeNotAllowedError) as caught:
            custom.create_batch(
                TENANT_A, **batch_payload(fuel_grade=GRADE_A))
        self.assertEqual(str(caught.exception),
                         'Fuel grade is not in the configured allowlist')
        custom_batch = custom.create_batch(
            TENANT_A, **batch_payload(fuel_grade='Diesel'))
        self.assertEqual(custom_batch['fuel_grade'], 'diesel')
        self.assertFalse(
            custom_batch['fuel_grade_allowlist_example_only'])
        self.assertEqual(custom_batch['fuel_grade_allowlist_label'],
                         'synthetic-test-grades')
        with self.assertRaises(batches.FuelBatchValidationError):
            batches.PilotFuelBatchStore(
                ':memory:', allowed_fuel_grades=['diesel'],
                allowlist_label=batches.EXAMPLE_ALLOWLIST_LABEL)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(batches.FuelBatchValidationError):
                batches.PilotFuelBatchStore(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(batches.FuelBatchValidationError):
                batches.PilotFuelBatchStore(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 1001):
            with self.assertRaises(batches.FuelBatchValidationError):
                batches.PilotFuelBatchStore(
                    ':memory:', max_batches_per_tenant=bad_max)
        for bad_grades in (
                '', b'', {}, [], [''], ['bad grade'], ['UPPER GRADE'],
                ['token=' + SECRET_MARKER], [7],
                ['diesel', 'DIESEL']):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                batches.PilotFuelBatchStore(
                    ':memory:', allowed_fuel_grades=bad_grades)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(batches.FuelBatchValidationError):
            batches.PilotFuelBatchStore(
                ':memory:', allowed_fuel_grades=[
                    f'grade-{index}' for index in range(65)])
        for bad_label in ('', '   ', 7, 'bad\nlabel',
                          'token=' + SECRET_MARKER, 'x' * 101):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                batches.PilotFuelBatchStore(
                    ':memory:', allowed_fuel_grades=['diesel'],
                    allowlist_label=bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        limited = batches.PilotFuelBatchStore(
            ':memory:', now=FakeClock(BASE), max_batches_per_tenant=1)
        self.addCleanup(limited.close)
        self.assertEqual(limited.max_batches_per_tenant, 1)
        first = limited.create_batch(TENANT_A, **batch_payload())
        self.assertEqual(first['revision'], 1)
        with self.assertRaises(batches.FuelBatchLimitError) as caught:
            limited.create_batch(
                TENANT_A, **batch_payload(
                    batch_label='Synthetic Batch B'))
        self.assertEqual(str(caught.exception),
                         'Fuel batch limit reached for this tenant')
        self.assertEqual(len(limited.list_batches(TENANT_A)), 1)
        # Duplicate label is checked before the count bound.
        with self.assertRaises(batches.FuelBatchConflictError) as caught:
            limited.create_batch(TENANT_A, **batch_payload())
        self.assertEqual(str(caught.exception),
                         'Batch label already exists in this tenant')
        self.assertEqual(len(limited.list_batches(TENANT_A)), 1)
        self.assertEqual(len(limited.list_history(TENANT_A)), 1)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-batches' / 'pilot.sqlite3'
            with batches.PilotFuelBatchStore(
                    path, now=FakeClock(BASE)) as disk:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                created = disk.create_batch(TENANT_A, **batch_payload())
                self.assertRegex(created['batch_id'],
                                 batches.BATCH_ID_PATTERN)
            disk.close()
            for call in (
                    lambda: disk.create_batch(TENANT_A, **batch_payload()),
                    lambda: disk.get_batch(TENANT_A, BAT_A),
                    lambda: disk.list_batches(TENANT_A),
                    lambda: disk.transition_quality(
                        TENANT_A, BAT_A, 'passed'),
                    lambda: disk.pass_batch(TENANT_A, BAT_A),
                    lambda: disk.fail_batch(TENANT_A, BAT_A),
                    lambda: disk.quarantine_batch(TENANT_A, BAT_A),
                    lambda: disk.drawdown_batch(TENANT_A, BAT_A, 1),
                    lambda: disk.drawdown(TENANT_A, BAT_A, 1),
                    lambda: disk.list_history(TENANT_A),
                    lambda: disk.list_audit(TENANT_A)):
                with self.assertRaises(
                        batches.FuelBatchStorageError) as caught:
                    call()
                self.assertEqual(str(caught.exception),
                                 'Fuel batch storage is closed')

        with batches.FuelBatchRegistry(
                ':memory:', now=lambda: BASE) as memory:
            alias_record = memory.create_batch(TENANT_A, **batch_payload())
            self.assertEqual(alias_record['quality_status'], 'pending')
        with self.assertRaises(batches.FuelBatchStorageError):
            memory.list_batches(TENANT_A)

        for bad_path in (123, '', '.', None):
            with self.assertRaises(
                    batches.FuelBatchStorageError) as caught:
                batches.PilotFuelBatchStore(bad_path)
            self.assertEqual(str(caught.exception),
                             'Fuel batch storage unavailable')
        with tempfile.TemporaryDirectory() as raw_tmp:
            directory_as_db = Path(raw_tmp) / 'is-a-directory'
            directory_as_db.mkdir()
            with self.assertRaises(batches.FuelBatchStorageError):
                batches.PilotFuelBatchStore(directory_as_db)
            symlink_path = Path(raw_tmp) / 'link.sqlite3'
            target = Path(raw_tmp) / 'target.sqlite3'
            target.write_text('', encoding='utf-8')
            try:
                symlink_path.symlink_to(target)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(batches.FuelBatchStorageError):
                    batches.PilotFuelBatchStore(symlink_path)

    def test_create_validation_secret_free_errors_and_unique_labels(self):
        store = batches.PilotFuelBatchStore(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       'ten\nb', 't' * 201, 7, []):
            with self.assertRaises(batches.FuelBatchValidationError):
                store.create_batch(tenant, **batch_payload())
            with self.assertRaises(batches.FuelBatchValidationError):
                store.get_batch(tenant, BAT_A)
            with self.assertRaises(batches.FuelBatchValidationError):
                store.list_batches(tenant)
            with self.assertRaises(batches.FuelBatchValidationError):
                store.list_history(tenant)
        for bad_id in (None, '', 'bad id', 'bat_SHORT', 7, [],
                       'bat_' + 'A' * 24, SECRET_MARKER):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                store.get_batch(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception),
                             'Fuel batch id is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            if bad_id is not None:
                with self.assertRaises(
                        batches.FuelBatchValidationError) as caught:
                    store.list_history(TENANT_A, bad_id)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertIsNone(store.get_batch(TENANT_A, BAT_A))
        for call in (
                lambda: store.pass_batch(TENANT_A, BAT_A),
                lambda: store.fail_batch(TENANT_A, BAT_A),
                lambda: store.quarantine_batch(TENANT_A, BAT_A),
                lambda: store.transition_quality(TENANT_A, BAT_A, 'passed'),
                lambda: store.drawdown_batch(TENANT_A, BAT_A, 1)):
            with self.assertRaises(
                    batches.FuelBatchNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception), 'Fuel batch not found')

        for bad_label in (None, 7, [], '', '   ', 'x' * 121,
                          'line\nbreak', 'del\x7flabel',
                          'token=' + SECRET_MARKER,
                          'password: ' + SECRET_MARKER,
                          'sk-' + SECRET_MARKER):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(batch_label=bad_label))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_grade in (None, 7, [], '', '   ', 'bad grade', 'UPPER',
                          'token=' + SECRET_MARKER, 'not-allowed'):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(fuel_grade=bad_grade))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_supplier in (None, 7, [], '', '   ', 'x' * 121,
                             'bad\nsupplier', 'token=' + SECRET_MARKER):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(supplier_label=bad_supplier))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_litres in (
                None, True, False, 0, -1, 1.5, '100', [], {},
                math.nan, math.inf, -math.inf, batches.MAX_LITRES + 1):
            with self.assertRaises(
                    batches.FuelBatchValidationError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(received_litres=bad_litres))
            self.assertEqual(
                str(caught.exception),
                'received_litres must be a positive integer from 1 to '
                '1000000000')
        for bad_date in (
                None, 7, [], '', '2026-12-21T00:00:00',
                datetime(2026, 12, 21, tzinfo=timezone.utc),
                '2026-02-30', '2026-1-1', '2026-12-21 ', '21-12-2026',
                'bad\n' + SECRET_MARKER):
            with self.assertRaises(
                    batches.FuelBatchValidationError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(received_date=bad_date))
            self.assertEqual(
                str(caught.exception),
                'received_date must be a valid YYYY-MM-DD date')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in (1, [], '', '   ', 'x' * 255, 'bad\nactor'):
            with self.assertRaises(batches.FuelBatchValidationError):
                store.create_batch(
                    TENANT_A, **batch_payload(actor=bad_actor))
        for extra_field in ('price', 'cost', 'currency', 'customer',
                            'contact', 'email', 'phone', 'address',
                            'secret', 'password', 'token', 'credentials',
                            'quality_certificate'):
            with self.assertRaises(
                    batches.FuelBatchValidationError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(
                        **{extra_field: SECRET_MARKER}))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.list_batches(TENANT_A), [])
        self.assertEqual(store.list_history(TENANT_A), [])

        created = store.create_batch(
            TENANT_A, batch_label='  Synthetic Batch A  ',
            fuel_grade='  EXAMPLE-GRADE-ALPHA  ',
            supplier_label='  Synthetic Supplier A  ',
            received_litres=100,
            received_date=date(2026, 12, 25))
        self.assertEqual(created['batch_label'], 'Synthetic Batch A')
        self.assertEqual(created['fuel_grade'], 'example-grade-alpha')
        self.assertEqual(created['supplier_label'], 'Synthetic Supplier A')
        self.assertEqual(created['received_date'], '2026-12-25')
        self.assertEqual(created['received_litres'], 100)
        self.assertEqual(created['remaining_litres'], 100)
        self.assertEqual(created['quality_status'], 'pending')
        # Duplicate normalized labels conflict per tenant without new event.
        events_before = len(store.list_history(TENANT_A))
        for duplicate in (
                'Synthetic Batch A', ' synthetic   batch a ',
                'SYNTHETIC BATCH A'):
            with self.assertRaises(
                    batches.FuelBatchConflictError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(batch_label=duplicate))
            self.assertEqual(str(caught.exception),
                             'Batch label already exists in this tenant')
        self.assertEqual(len(store.list_history(TENANT_A)), events_before)
        # Same label may exist independently in another tenant.
        other = store.create_batch(TENANT_B, **batch_payload())
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(store.list_history(TENANT_B)), 1)
        # Label, date-object/leap date and max litre boundary are accepted.
        boundary = store.create_batch(
            TENANT_A, batch_label='B' * 120, fuel_grade=GRADE_B,
            supplier_label='S' * 120, received_litres=batches.MAX_LITRES,
            received_date=date(2028, 2, 29))
        self.assertEqual(len(boundary['batch_label']), 120)
        self.assertEqual(len(boundary['supplier_label']), 120)
        self.assertEqual(boundary['received_date'], '2028-02-29')
        self.assertEqual(boundary['received_litres'], batches.MAX_LITRES)
        self.assertEqual(boundary['remaining_litres'], batches.MAX_LITRES)


class QualityLifecycleAndDrawdownTests(unittest.TestCase):
    def test_quality_status_transitions_illegal_errors_and_triggers(self):
        clock = FakeClock(BASE)
        store = batches.PilotFuelBatchStore(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        created = store.create_batch(
            TENANT_A, batch_label='  Synthetic Batch A  ',
            fuel_grade=GRADE_A, supplier_label='Synthetic Supplier A',
            received_litres=100, received_date='2026-12-25', actor='alice')
        self.assertEqual(created, {
            'tenant_id': TENANT_A,
            'batch_id': 'bat_' + '0' * 24,
            'batch_label': 'Synthetic Batch A',
            'fuel_grade': 'example-grade-alpha',
            'supplier_label': 'Synthetic Supplier A',
            'received_litres': 100,
            'remaining_litres': 100,
            'drawn_litres': 0,
            'received_date': '2026-12-25',
            'quality_status': 'pending',
            'is_pending': True,
            'is_passed': False,
            'is_failed': False,
            'is_quarantined': False,
            'is_depleted': False,
            'revision': 1,
            'created_by': 'alice',
            'created_at': iso(BASE),
            'updated_by': 'alice',
            'updated_at': iso(BASE),
            'quality_changed_by': None,
            'quality_changed_at': None,
            'last_drawn_by': None,
            'last_drawn_at': None,
            'fuel_grade_allowlist_example_only': True,
            'fuel_grade_allowlist_label':
                batches.EXAMPLE_ALLOWLIST_LABEL,
            'fuel_grade_allowlist_notice':
                batches.EXAMPLE_ALLOWLIST_NOTICE,
            'external_calls': 0,
        })
        self.assertEqual(store.get_batch(TENANT_A, created['batch_id']),
                         created)
        self.assertIsNone(store.get_batch(TENANT_B, created['batch_id']))
        self.assertEqual(store.list_history(TENANT_A)[0]['detail'], {
            'batch_label': 'Synthetic Batch A',
            'fuel_grade': 'example-grade-alpha',
            'supplier_label': 'Synthetic Supplier A',
            'received_litres': 100,
            'remaining_litres': 100,
            'received_date': '2026-12-25',
            'quality_status': 'pending',
            'revision': 1,
        })

        # Same-status and illegal moves fail with clear transition errors.
        with self.assertRaises(batches.FuelBatchTransitionError) as caught:
            store.transition_quality(TENANT_A, created['batch_id'], 'pending')
        self.assertEqual(str(caught.exception),
                         'Batch quality is already pending')
        self.assertEqual(len(store.list_history(TENANT_A)), 1)

        clock.value = BASE + 10 * SECOND
        passed = store.pass_batch(
            TENANT_A, created['batch_id'], actor='bob',
            reason='Synthetic quality check passed')
        self.assertEqual(passed['quality_status'], 'passed')
        self.assertTrue(passed['is_passed'])
        self.assertFalse(passed['is_pending'])
        self.assertEqual(passed['revision'], 2)
        self.assertEqual(passed['quality_changed_by'], 'bob')
        self.assertEqual(passed['quality_changed_at'], iso(BASE + 10 * SECOND))
        self.assertEqual(passed['updated_by'], 'bob')
        self.assertEqual(passed['updated_at'], iso(BASE + 10 * SECOND))
        self.assertEqual(passed['remaining_litres'], 100)
        pass_event = store.list_history(TENANT_A)[-1]
        self.assertEqual(pass_event['action'], 'quality_changed')
        self.assertEqual(pass_event['detail'], {
            'from_status': 'pending', 'to_status': 'passed',
            'reason': 'Synthetic quality check passed', 'revision': 2,
        })
        with self.assertRaises(batches.FuelBatchTransitionError) as caught:
            store.pass_batch(TENANT_A, created['batch_id'])
        self.assertEqual(str(caught.exception),
                         'Batch quality is already passed')
        history_before = store.list_history(TENANT_A)
        with self.assertRaises(batches.FuelBatchTransitionError) as caught:
            store.fail_batch(TENANT_A, created['batch_id'])
        self.assertEqual(
            str(caught.exception),
            'Invalid batch quality transition from passed to failed')
        self.assertEqual(store.get_batch(TENANT_A, created['batch_id']),
                         passed)
        self.assertEqual(store.list_history(TENANT_A), history_before)

        clock.value = BASE + 20 * SECOND
        quarantined = store.quarantine_batch(
            TENANT_A, created['batch_id'], actor='carol',
            reason='Synthetic investigation hold')
        self.assertEqual(quarantined['quality_status'], 'quarantined')
        self.assertTrue(quarantined['is_quarantined'])
        self.assertEqual(quarantined['revision'], 3)
        self.assertEqual(quarantined['quality_changed_by'], 'carol')
        self.assertEqual(store.list_history(TENANT_A)[-1]['detail'], {
            'from_status': 'passed', 'to_status': 'quarantined',
            'reason': 'Synthetic investigation hold', 'revision': 3,
        })
        # Quarantined can be resolved legally to passed or failed.
        clock.value = BASE + 30 * SECOND
        released = store.pass_batch(
            TENANT_A, created['batch_id'], actor='dave',
            reason='Synthetic recheck passed')
        self.assertEqual(released['quality_status'], 'passed')
        self.assertEqual(released['revision'], 4)
        clock.value = BASE + 40 * SECOND
        quarantined_again = store.quarantine_batch(
            TENANT_A, created['batch_id'], actor='erin')
        self.assertEqual(quarantined_again['revision'], 5)
        clock.value = BASE + 50 * SECOND
        failed_after_quarantine = store.fail_batch(
            TENANT_A, created['batch_id'], actor='frank',
            reason='Synthetic recheck failed')
        self.assertEqual(failed_after_quarantine['quality_status'], 'failed')
        self.assertTrue(failed_after_quarantine['is_failed'])
        self.assertEqual(failed_after_quarantine['revision'], 6)
        with self.assertRaises(batches.FuelBatchTransitionError) as caught:
            store.pass_batch(TENANT_A, created['batch_id'])
        self.assertEqual(
            str(caught.exception),
            'Invalid batch quality transition from failed to passed')
        with self.assertRaises(batches.FuelBatchTransitionError) as caught:
            store.fail_batch(TENANT_A, created['batch_id'])
        self.assertEqual(str(caught.exception),
                         'Batch quality is already failed')
        # Failed can be quarantined then resolved to passed.
        clock.value = BASE + 60 * SECOND
        failed_quarantine = store.quarantine_batch(
            TENANT_A, created['batch_id'], actor='grace')
        self.assertEqual(failed_quarantine['revision'], 7)
        clock.value = BASE + 70 * SECOND
        resolved_pass = store.transition_quality(
            TENANT_A, created['batch_id'], 'passed', actor='heidi')
        self.assertEqual(resolved_pass['quality_status'], 'passed')
        self.assertEqual(resolved_pass['revision'], 8)
        # Pending can transition directly to failed/quarantined.
        pending_fail = store.create_batch(
            TENANT_A, **batch_payload(batch_label='Pending Fail Batch'))
        failed_direct = store.fail_batch(
            TENANT_A, pending_fail['batch_id'], actor='ivan')
        self.assertEqual(failed_direct['quality_status'], 'failed')
        self.assertEqual(failed_direct['revision'], 2)
        pending_quarantine = store.create_batch(
            TENANT_A, **batch_payload(batch_label='Pending Quarantine Batch'))
        quarantine_direct = store.quarantine_batch(
            TENANT_A, pending_quarantine['batch_id'], actor='judy')
        self.assertEqual(quarantine_direct['quality_status'], 'quarantined')
        self.assertEqual(quarantine_direct['revision'], 2)

        actions = [event['action'] for event in
                   store.list_history(TENANT_A, created['batch_id'])]
        self.assertEqual(actions, [
            'created', 'quality_changed', 'quality_changed',
            'quality_changed', 'quality_changed', 'quality_changed',
            'quality_changed', 'quality_changed',
        ])

        # Validation, extra financial/contact fields, secret reason, and
        # foreign/missing mutations never mutate or echo raw inputs.
        with self.assertRaises(batches.FuelBatchValidationError) as caught:
            store.transition_quality(TENANT_A, created['batch_id'], 'bad')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        history_before = store.list_history(TENANT_A)
        for call in (
                lambda: store.pass_batch(
                    TENANT_A, created['batch_id'], price=SECRET_MARKER),
                lambda: store.fail_batch(
                    TENANT_A, created['batch_id'], customer=SECRET_MARKER),
                lambda: store.quarantine_batch(
                    TENANT_A, created['batch_id'], email=SECRET_MARKER),
                lambda: store.transition_quality(
                    TENANT_A, created['batch_id'], 'quarantined',
                    reason='password=' + SECRET_MARKER)):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.get_batch(TENANT_A, created['batch_id']),
                         resolved_pass)
        self.assertEqual(store.list_history(TENANT_A), history_before)

        # Append-only/immutable/transition triggers at SQLite level.
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_fuel_batches'
                ' WHERE tenant_id=? AND batch_id=?',
                (TENANT_A, created['batch_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_fuel_batches SET batch_label=?'
                ' WHERE tenant_id=? AND batch_id=?',
                ('Tampered', TENANT_A, created['batch_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_fuel_batches SET quality_status=?, revision=9'
                ' WHERE tenant_id=? AND batch_id=?',
                ('failed', TENANT_A, created['batch_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_fuel_batches SET quality_status=?, revision=9'
                ' WHERE tenant_id=? AND batch_id=?',
                ('passed', TENANT_A, created['batch_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_fuel_batch_events SET actor=?'
                ' WHERE event_id=1', ('mallory',))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_fuel_batch_events WHERE event_id=1')
        store._db.rollback()
        self.assertEqual(store.get_batch(TENANT_A, created['batch_id']),
                         resolved_pass)
        self.assertEqual(store.list_history(TENANT_A), history_before)

    def test_drawdown_quality_restrictions_zero_floor_and_audit(self):
        clock = FakeClock(BASE)
        store = batches.PilotFuelBatchStore(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        created = store.create_batch(
            TENANT_A, **batch_payload(), actor='alice')
        batch_id = created['batch_id']
        # Pending cannot be drawn down.
        with self.assertRaises(batches.FuelBatchStateError) as caught:
            store.drawdown_batch(TENANT_A, batch_id, 10)
        self.assertEqual(str(caught.exception),
                         'Batch quality must be passed before drawdown')
        self.assertEqual(len(store.list_history(TENANT_A)), 1)
        # Failed and quarantined batches cannot be drawn down.
        failed = store.create_batch(
            TENANT_A, **batch_payload(batch_label='Failed Batch'))
        store.fail_batch(TENANT_A, failed['batch_id'])
        with self.assertRaises(batches.FuelBatchStateError) as caught:
            store.drawdown_batch(TENANT_A, failed['batch_id'], 10)
        self.assertEqual(str(caught.exception),
                         'Failed batch cannot be drawn down')
        quarantined = store.create_batch(
            TENANT_A, **batch_payload(batch_label='Quarantined Batch'))
        store.quarantine_batch(TENANT_A, quarantined['batch_id'])
        with self.assertRaises(batches.FuelBatchStateError) as caught:
            store.drawdown_batch(TENANT_A, quarantined['batch_id'], 10)
        self.assertEqual(str(caught.exception),
                         'Quarantined batch cannot be drawn down')

        clock.value = BASE + 10 * SECOND
        passed = store.pass_batch(TENANT_A, batch_id, actor='bob')
        self.assertEqual(passed['revision'], 2)
        history_before_invalid = store.list_history(TENANT_A)
        for bad_litres in (
                None, True, False, 0, -1, 1.5, '30', [], {},
                math.nan, math.inf, batches.MAX_LITRES + 1):
            with self.assertRaises(
                    batches.FuelBatchValidationError) as caught:
                store.drawdown_batch(TENANT_A, batch_id, bad_litres)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.list_history(TENANT_A), history_before_invalid)

        clock.value = BASE + 20 * SECOND
        partial = store.drawdown_batch(
            TENANT_A, batch_id, 30, actor='carol',
            reason='Synthetic tank transfer')
        self.assertEqual(partial['received_litres'], 100)
        self.assertEqual(partial['remaining_litres'], 70)
        self.assertEqual(partial['drawn_litres'], 30)
        self.assertEqual(partial['quality_status'], 'passed')
        self.assertEqual(partial['is_depleted'], False)
        self.assertEqual(partial['revision'], 3)
        self.assertEqual(partial['updated_by'], 'carol')
        self.assertEqual(partial['updated_at'], iso(BASE + 20 * SECOND))
        self.assertEqual(partial['last_drawn_by'], 'carol')
        self.assertEqual(partial['last_drawn_at'], iso(BASE + 20 * SECOND))
        self.assertEqual(partial['quality_changed_by'], 'bob')
        self.assertEqual(partial['quality_changed_at'], iso(BASE + 10 * SECOND))
        event = store.list_history(TENANT_A)[-1]
        self.assertEqual(event['action'], 'drawn_down')
        self.assertEqual(event['detail'], {
            'litres_drawn': 30,
            'previous_remaining_litres': 100,
            'remaining_litres': 70,
            'received_litres': 100,
            'quality_status': 'passed',
            'reason': 'Synthetic tank transfer',
            'revision': 3,
        })

        # Overdraw is refused with no partial state/event; exact zero allowed.
        clock.value = BASE + 30 * SECOND
        before_overdraw = (store.get_batch(TENANT_A, batch_id),
                           store.list_history(TENANT_A))
        with self.assertRaises(
                batches.FuelBatchDrawdownExceededError) as caught:
            store.drawdown_batch(TENANT_A, batch_id, 71)
        self.assertEqual(str(caught.exception),
                         'Drawdown exceeds remaining litres')
        self.assertEqual((store.get_batch(TENANT_A, batch_id),
                          store.list_history(TENANT_A)), before_overdraw)
        clock.value = BASE + 40 * SECOND
        depleted = store.drawdown(
            TENANT_A, batch_id, 70, actor='dan')
        self.assertEqual(depleted['remaining_litres'], 0)
        self.assertEqual(depleted['drawn_litres'], 100)
        self.assertEqual(depleted['quality_status'], 'passed')
        self.assertTrue(depleted['is_depleted'])
        self.assertEqual(depleted['revision'], 4)
        self.assertEqual(store.list_history(TENANT_A)[-1]['detail'], {
            'litres_drawn': 70,
            'previous_remaining_litres': 70,
            'remaining_litres': 0,
            'received_litres': 100,
            'quality_status': 'passed',
            'reason': None,
            'revision': 4,
        })
        history_before_zero = store.list_history(TENANT_A)
        with self.assertRaises(
                batches.FuelBatchDrawdownExceededError) as caught:
            store.drawdown_batch(TENANT_A, batch_id, 1)
        self.assertEqual(str(caught.exception),
                         'Drawdown exceeds remaining litres')
        self.assertEqual(store.list_history(TENANT_A), history_before_zero)
        self.assertEqual(store.get_batch(TENANT_A, batch_id)['remaining_litres'],
                         0)
        # Depleted passed batch can still be quarantined; drawdown then refused.
        quarantined_depleted = store.quarantine_batch(
            TENANT_A, batch_id, actor='erin')
        self.assertTrue(quarantined_depleted['is_depleted'])
        self.assertEqual(quarantined_depleted['remaining_litres'], 0)
        self.assertEqual(quarantined_depleted['quality_status'], 'quarantined')
        with self.assertRaises(batches.FuelBatchStateError) as caught:
            store.drawdown_batch(TENANT_A, batch_id, 1)
        self.assertEqual(str(caught.exception),
                         'Quarantined batch cannot be drawn down')
        self.assertEqual(store.get_batch(TENANT_A, batch_id)['remaining_litres'],
                         0)

        # Missing/foreign drawdowns are generic not-found; extra fields/secret
        # reason rejected without mutation or marker echo.
        history_before = store.list_history(TENANT_A)
        for call in (
                lambda: store.drawdown_batch(TENANT_A, BAT_A, 1),
                lambda: store.drawdown_batch(TENANT_A, BAT_B, 1),
                lambda: store.drawdown_batch(
                    TENANT_B, batch_id, 1),
                lambda: store.drawdown_batch(
                    TENANT_A, failed['batch_id'], 1,
                    price=SECRET_MARKER),
                lambda: store.drawdown_batch(
                    TENANT_A, failed['batch_id'], 1,
                    customer=SECRET_MARKER),
                lambda: store.drawdown_batch(
                    TENANT_A, failed['batch_id'], 1,
                    email=SECRET_MARKER),
                lambda: store.drawdown_batch(
                    TENANT_A, failed['batch_id'], 1,
                    reason='password=' + SECRET_MARKER)):
            with self.assertRaises(batches.FuelBatchError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.list_history(TENANT_A), history_before)


class IsolationPersistenceConcurrencyTests(unittest.TestCase):
    def test_tenant_isolation_filters_history_redaction_and_pagination(self):
        clock = FakeClock(BASE)
        store = batches.PilotFuelBatchStore(
            ':memory:', now=clock,
            id_generator=DeterministicIds([
                BAT_A, BAT_A, BAT_B, BAT_C]))
        self.addCleanup(store.close)
        a1 = store.create_batch(
            TENANT_A, batch_label='Batch Shared', fuel_grade=GRADE_A,
            supplier_label='Synthetic Supplier A', received_litres=100,
            received_date='2026-12-25',
            actor='token=' + SECRET_MARKER)
        b1 = store.create_batch(
            TENANT_B, batch_label='Batch Shared', fuel_grade=GRADE_B,
            supplier_label='Synthetic Supplier B', received_litres=200,
            received_date='2026-12-25')
        a2 = store.create_batch(
            TENANT_A, batch_label='Batch Second', fuel_grade=GRADE_B,
            supplier_label='Synthetic Supplier B', received_litres=50,
            received_date='2026-12-20')
        a3 = store.create_batch(
            TENANT_A, batch_label='Batch Third', fuel_grade=GRADE_A,
            supplier_label='Synthetic Supplier A', received_litres=25,
            received_date='2026-12-18')
        self.assertEqual(a1['batch_id'], BAT_A)
        self.assertEqual(b1['batch_id'], BAT_A)
        self.assertEqual(a2['batch_id'], BAT_B)
        self.assertEqual(a3['batch_id'], BAT_C)
        self.assertEqual(a1['created_by'], batches.REDACTED)
        self.assertEqual(store.list_history(TENANT_A, BAT_A)[0]['actor'],
                         batches.REDACTED)
        self.assertEqual(store.get_batch(TENANT_A, BAT_A), a1)
        self.assertEqual(store.get_batch(TENANT_B, BAT_A), b1)
        self.assertIsNone(store.get_batch(TENANT_B, BAT_B))
        self.assertIsNone(store.get_batch('tenant_gamma', BAT_A))

        # Mutating tenant A's same batch_id never changes tenant B's record.
        store.pass_batch(TENANT_A, BAT_A, actor='operator-a')
        store.drawdown_batch(TENANT_A, BAT_A, 30, actor='operator-a')
        store.fail_batch(TENANT_A, BAT_B, actor='operator-a')
        self.assertEqual(store.get_batch(TENANT_B, BAT_A), b1)
        self.assertEqual(store.get_batch(TENANT_B, BAT_A)['quality_status'],
                         'pending')
        # Tenant B can independently pass/draw its same-id record.
        clock.value = BASE + 10 * SECOND
        b_passed = store.pass_batch(
            TENANT_B, BAT_A, actor='password=' + SECRET_MARKER)
        self.assertEqual(b_passed['quality_status'], 'passed')
        self.assertEqual(b_passed['quality_changed_by'], batches.REDACTED)
        b_drawn = store.drawdown_batch(TENANT_B, BAT_A, 50)
        self.assertEqual(b_drawn['remaining_litres'], 150)
        self.assertEqual(b_drawn['quality_status'], 'passed')
        self.assertEqual(store.get_batch(TENANT_A, BAT_A)['remaining_litres'],
                         70)
        self.assertEqual(store.get_batch(TENANT_A, BAT_A)['quality_status'],
                         'passed')
        self.assertEqual(store.get_batch(TENANT_A, BAT_B)['quality_status'],
                         'failed')

        # Deterministic sorting by received_date ASC then batch_id and filters.
        listed_a = store.list_batches(TENANT_A)
        self.assertEqual([item['batch_id'] for item in listed_a],
                         [BAT_C, BAT_B, BAT_A])
        self.assertEqual([item['received_litres'] for item in listed_a],
                         [25, 50, 100])
        self.assertEqual([item['batch_id'] for item in
                          store.list_batches(
                              TENANT_A, fuel_grade=GRADE_A)],
                         [BAT_C, BAT_A])
        self.assertEqual([item['batch_id'] for item in
                          store.list_batches(
                              TENANT_A, quality_status='passed')],
                         [BAT_A])
        self.assertEqual([item['batch_id'] for item in
                          store.list_batches(
                              TENANT_A, quality_status='failed')],
                         [BAT_B])
        self.assertEqual([item['batch_id'] for item in
                          store.list_batches(
                              TENANT_A, quality_status='pending')],
                         [BAT_C])
        self.assertEqual([item['batch_id'] for item in
                          store.list_batches(
                              TENANT_A,
                              supplier_label='Synthetic Supplier A')],
                         [BAT_C, BAT_A])
        self.assertEqual([item['batch_id'] for item in
                          store.list_batches(
                              TENANT_A, fuel_grade=GRADE_B,
                              quality_status='failed')],
                         [BAT_B])
        self.assertEqual([item['batch_id'] for item in
                          store.list_batches(TENANT_A, limit=1, offset=1)],
                         [BAT_B])
        self.assertEqual(len(store.list_batches(TENANT_B)), 1)
        self.assertEqual(store.list_batches(TENANT_B)[0]['batch_id'], BAT_A)

        for bad_grade in ('bad grade', 'not-allowed',
                          'token=' + SECRET_MARKER, '', 7):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                store.list_batches(TENANT_A, fuel_grade=bad_grade)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_status in ('open', '', 'PASSED', 7, []):
            with self.assertRaises(batches.FuelBatchValidationError):
                store.list_batches(TENANT_A, quality_status=bad_status)
        for bad_supplier in ('', '   ', 'token=' + SECRET_MARKER):
            with self.assertRaises(batches.FuelBatchValidationError) as caught:
                store.list_batches(TENANT_A, supplier_label=bad_supplier)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_limit in (0, 501, True, 1.5, '2'):
            with self.assertRaises(batches.FuelBatchValidationError):
                store.list_batches(TENANT_A, limit=bad_limit)
            with self.assertRaises(batches.FuelBatchValidationError):
                store.list_history(TENANT_A, limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(batches.FuelBatchValidationError):
                store.list_batches(TENANT_A, offset=bad_offset)
            with self.assertRaises(batches.FuelBatchValidationError):
                store.list_history(TENANT_A, offset=bad_offset)
        for bad_action in ('deleted', '', 'CREATED', 7, SECRET_MARKER):
            with self.assertRaises(
                    batches.FuelBatchValidationError) as caught:
                store.list_history(TENANT_A, action=bad_action)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        history_a = store.list_history(TENANT_A)
        self.assertEqual(len(history_a), 6)
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in history_a))
        self.assertEqual(store.list_audit(TENANT_A), history_a)
        self.assertEqual([item['action'] for item in
                          store.list_history(TENANT_A, BAT_A)],
                         ['created', 'quality_changed', 'drawn_down'])
        self.assertEqual(len(store.list_history(
            TENANT_A, action='drawn_down')), 1)
        self.assertEqual(len(store.list_history(
            TENANT_A, action='quality_changed')), 2)
        self.assertEqual(store.list_history(
            TENANT_A, limit=1, offset=1)[0]['event_id'],
            history_a[1]['event_id'])
        history_b = store.list_history(TENANT_B)
        self.assertEqual([item['action'] for item in history_b],
                         ['created', 'quality_changed', 'drawn_down'])
        self.assertEqual(store.list_history(
            TENANT_A, BAT_B, action='quality_changed'),
            [item for item in history_a
             if item['batch_id'] == BAT_B
             and item['action'] == 'quality_changed'])
        self.assertEqual(store.list_history('tenant_gamma'), [])
        self.assertEqual(store.list_audit('tenant_gamma'), [])

        # Cross-tenant missing mutations are generic not-found, non-mutating.
        b_before = store.get_batch(TENANT_B, BAT_A)
        for call in (
                lambda: store.pass_batch(TENANT_B, BAT_B),
                lambda: store.fail_batch(TENANT_B, BAT_B),
                lambda: store.quarantine_batch(TENANT_B, BAT_B),
                lambda: store.drawdown_batch(TENANT_B, BAT_B, 1),
                lambda: store.drawdown_batch(TENANT_B, BAT_C, 1)):
            with self.assertRaises(
                    batches.FuelBatchNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception), 'Fuel batch not found')
        self.assertEqual(store.get_batch(TENANT_B, BAT_A), b_before)

        # JSON-safe views contain no secret marker or contact details.
        blob = json.dumps({
            'batches_a': store.list_batches(TENANT_A),
            'batches_b': store.list_batches(TENANT_B),
            'history_a': history_a,
            'history_b': history_b,
        }, sort_keys=True, allow_nan=False)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertNotIn('@example.', blob)

    def test_persistence_reopen_schema_raw_bytes_and_triggers(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-batch-policy' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = batches.PilotFuelBatchStore(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            created = store.create_batch(
                TENANT_A, **batch_payload(), actor='ops')
            clock.value = BASE + 10 * SECOND
            passed = store.pass_batch(
                TENANT_A, created['batch_id'],
                actor='token=' + SECRET_MARKER)
            self.assertEqual(passed['quality_changed_by'], batches.REDACTED)
            clock.value = BASE + 20 * SECOND
            drawn = store.drawdown_batch(
                TENANT_A, created['batch_id'], 30,
                actor='password=' + SECRET_MARKER)
            self.assertEqual(drawn['remaining_litres'], 70)
            self.assertEqual(drawn['last_drawn_by'], batches.REDACTED)
            self.assertEqual(drawn['revision'], 3)
            history_before = store.list_history(TENANT_A)
            self.assertEqual(len(history_before), 3)
            self.assertEqual([item['actor'] for item in history_before],
                             ['ops', batches.REDACTED, batches.REDACTED])
            self.assertNotIn(SECRET_MARKER,
                             json.dumps(history_before, sort_keys=True))

            # Rejected secret/price/contact inputs leave no marker in DB bytes.
            with self.assertRaises(batches.FuelBatchSecretError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(
                        batch_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    batches.FuelBatchValidationError) as caught:
                store.create_batch(
                    TENANT_A, **batch_payload(price=SECRET_MARKER))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A), history_before)

            columns = set()
            for table in (batches.BATCHES_TABLE, batches.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'price', 'cost', 'currency', 'customer', 'invoice',
                    'payment', 'email', 'phone', 'address', 'contact',
                    'secret', 'credential', 'password', 'token', 'cookie',
                    'authorization', 'api_key', 'notes'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'batch_id', 'batch_label', 'batch_label_key',
                'fuel_grade', 'supplier_label', 'received_litres',
                'remaining_litres', 'received_date', 'quality_status',
                'revision', 'created_by', 'created_at', 'updated_by',
                'updated_at', 'quality_changed_by', 'quality_changed_at',
                'last_drawn_by', 'last_drawn_at', 'event_id', 'action',
                'actor', 'at', 'detail',
            })
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

            store.close()
            store.close()
            reopened = batches.PilotFuelBatchStore(
                path, now=lambda: BASE + 30 * SECOND)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_batch(
                TENANT_A, created['batch_id']), drawn)
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_before)
            depleted = reopened.drawdown_batch(
                TENANT_A, created['batch_id'], 70, actor='ops')
            self.assertEqual(depleted['remaining_litres'], 0)
            self.assertEqual(depleted['drawn_litres'], 100)
            self.assertTrue(depleted['is_depleted'])
            self.assertEqual(depleted['quality_status'], 'passed')
            self.assertEqual(depleted['revision'], 4)
            history_after = reopened.list_history(TENANT_A)
            self.assertEqual(len(history_after), 4)
            self.assertEqual([item['action'] for item in history_after],
                             ['created', 'quality_changed', 'drawn_down',
                              'drawn_down'])

            # Append-only/immutable/remaining/transition triggers persist.
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_fuel_batches'
                    ' WHERE tenant_id=? AND batch_id=?',
                    (TENANT_A, created['batch_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_fuel_batches SET batch_label=?'
                    ' WHERE tenant_id=? AND batch_id=?',
                    ('Tampered', TENANT_A, created['batch_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_fuel_batches SET received_date=?, revision=5'
                    ' WHERE tenant_id=? AND batch_id=?',
                    ('2026-12-01', TENANT_A, created['batch_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_fuel_batches SET remaining_litres=1,'
                    ' revision=5 WHERE tenant_id=? AND batch_id=?',
                    (TENANT_A, created['batch_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_fuel_batches SET remaining_litres=-1,'
                    ' revision=5 WHERE tenant_id=? AND batch_id=?',
                    (TENANT_A, created['batch_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_fuel_batches SET quality_status=?,'
                    ' revision=5 WHERE tenant_id=? AND batch_id=?',
                    ('failed', TENANT_A, created['batch_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_fuel_batch_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_fuel_batch_events WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A), history_after)
            self.assertEqual(reopened.get_batch(
                TENANT_A, created['batch_id']), depleted)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

    def test_concurrent_limit_and_drawdown_serialization(self):
        store = batches.PilotFuelBatchStore(
            ':memory:', now=FakeClock(BASE), max_batches_per_tenant=3)
        self.addCleanup(store.close)
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(
                store.create_batch, TENANT_A, **batch_payload(
                    batch_label=f'Batch {index}'))
                for index in range(8)]
            successes = 0
            limit_errors = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except batches.FuelBatchLimitError:
                    limit_errors += 1
        self.assertEqual((successes, limit_errors), (3, 5))
        self.assertEqual(len(store.list_batches(TENANT_A)), 3)
        self.assertEqual(len(store.list_history(TENANT_A)), 3)
        existing_label = store.list_batches(TENANT_A)[0]['batch_label']
        with self.assertRaises(batches.FuelBatchConflictError):
            store.create_batch(
                TENANT_A, **batch_payload(batch_label=existing_label))
        self.assertEqual(len(store.list_batches(TENANT_A)), 3)

        # Tenant B: one batch passed, then twelve concurrent 10L drawdowns
        # serialize so exactly ten reach zero remaining; two exceed remaining.
        batch_b = store.create_batch(
            TENANT_B, **batch_payload(batch_label='Concurrent Draw Batch'))
        store.pass_batch(TENANT_B, batch_b['batch_id'])
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(
                store.drawdown_batch, TENANT_B, batch_b['batch_id'], 10,
                actor=f'worker-{index}') for index in range(12)]
            draw_successes = 0
            exceeded = 0
            for future in futures:
                try:
                    future.result()
                    draw_successes += 1
                except batches.FuelBatchDrawdownExceededError as error:
                    self.assertEqual(str(error),
                                     'Drawdown exceeds remaining litres')
                    exceeded += 1
        self.assertEqual((draw_successes, exceeded), (10, 2))
        final = store.get_batch(TENANT_B, batch_b['batch_id'])
        self.assertEqual(final['remaining_litres'], 0)
        self.assertEqual(final['drawn_litres'], 100)
        self.assertEqual(final['quality_status'], 'passed')
        self.assertTrue(final['is_depleted'])
        self.assertEqual(final['revision'], 12)
        history_b = store.list_history(TENANT_B)
        self.assertEqual(len(history_b), 1 + 1 + 10)
        self.assertEqual(
            [item['action'] for item in history_b].count('drawn_down'), 10)
        self.assertEqual(len(store.list_batches(TENANT_A)), 3)

    def test_clock_formats_explicit_at_import_schema_and_commercial_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = batches.PilotFuelBatchStore(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_batch = aware.create_batch(TENANT_A, **batch_payload())
        self.assertEqual(aware_batch['created_at'], iso(BASE))
        self.assertEqual(aware_batch['updated_at'], iso(BASE))
        epoch = batches.PilotFuelBatchStore(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_batch(
            TENANT_A, **batch_payload())['updated_at'], iso(BASE))
        iso_clock = batches.PilotFuelBatchStore(
            ':memory:', now=lambda: '2026-12-21T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_batch(
            TENANT_A, **batch_payload())['updated_at'], iso(BASE))
        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 21),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = batches.PilotFuelBatchStore(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    batches.FuelBatchValidationError) as caught:
                bad_store.create_batch(TENANT_A, **batch_payload())
            self.assertEqual(str(caught.exception),
                             'Fuel batch clock is invalid')
            self.assertEqual(bad_store.list_batches(TENANT_A), [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = batches.PilotFuelBatchStore(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(
                batches.FuelBatchValidationError) as caught:
            raising.create_batch(TENANT_A, **batch_payload())
        self.assertEqual(str(caught.exception),
                         'Fuel batch clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Explicit aware at overrides a bad clock; malformed/naive at fails
        # cleanly without mutation/history.
        override = batches.PilotFuelBatchStore(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(override.close)
        first = override.create_batch(
            TENANT_A, **batch_payload(batch_label='First Clock Batch'))
        override._now = FakeClock('bad clock value')
        second = override.create_batch(
            TENANT_A, **batch_payload(batch_label='Second Clock Batch'),
            at=(BASE + 5 * SECOND).astimezone(plus8))
        self.assertEqual(second['created_at'], iso(BASE + 5 * SECOND))
        passed = override.pass_batch(
            TENANT_A, first['batch_id'],
            at=(BASE + 10 * SECOND).astimezone(plus8))
        self.assertEqual(passed['quality_changed_at'],
                         iso(BASE + 10 * SECOND))
        drawn = override.drawdown_batch(
            TENANT_A, first['batch_id'], 10,
            at=(BASE + 15 * SECOND).astimezone(plus8))
        self.assertEqual(drawn['last_drawn_at'], iso(BASE + 15 * SECOND))
        history_before = override.list_history(TENANT_A)
        for bad_at in ('bad', datetime(2026, 12, 21), True, [],
                       SECRET_MARKER, '2026-12-21T00:00:00'):
            with self.assertRaises(
                    batches.FuelBatchValidationError) as caught:
                override.drawdown_batch(
                    TENANT_A, first['batch_id'], 1, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(override.list_history(TENANT_A), history_before)

        source = Path(batches.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        allowed_imports = {
            '__future__', 'collections.abc', 'datetime', 'json', 'math',
            'pathlib', 're', 'secrets', 'sqlite3', 'threading', 'time',
            'unicodedata', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed_imports,
                             imported - allowed_imports)
        for forbidden in (
                'urllib', 'http', 'socket', 'ssl', 'smtplib', 'subprocess',
                'requests', 'ftplib', 'telnetlib', 'dns', 'asyncio'):
            self.assertFalse(any(
                name == forbidden or name.startswith(forbidden + '.')
                for name in imported), (forbidden, imported))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = (func.id if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute)
                        else '')
                self.assertNotIn(name.lower(), {
                    'urlopen', 'request', 'getaddrinfo', 'create_connection',
                    'socket', 'sendmail', 'popen', 'system', 'run',
                    'check_output', 'exec', 'eval',
                }, name)

        # Public results/history are strict JSON safe and contain no prices,
        # costs, currencies, customers or buyer/contact markers.
        store = batches.PilotFuelBatchStore(
            ':memory:', now=lambda: BASE)
        self.addCleanup(store.close)
        record = store.create_batch(
            TENANT_A, batch_label='Synthetic Lot A', fuel_grade=GRADE_A,
            supplier_label='Synthetic Supplier A', received_litres=100,
            received_date='2026-12-25')
        store.pass_batch(TENANT_A, record['batch_id'])
        store.drawdown_batch(TENANT_A, record['batch_id'], 25)
        result = {
            'batches': store.list_batches(TENANT_A),
            'history': store.list_history(TENANT_A),
        }
        blob = json.dumps(result, sort_keys=True, allow_nan=False).lower()
        for marker in ('price', 'pricing', 'currency', 'invoice', 'payment',
                       'revenue', '$', 'usd', 'customer', 'buyer', 'cost'):
            self.assertNotIn(marker, blob)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertEqual(set(batches.QUALITY_STATUSES), {
            'pending', 'passed', 'failed', 'quarantined'})
        current = store.get_batch(TENANT_A, record['batch_id'])
        self.assertEqual(current['remaining_litres'], 75)
        self.assertEqual(current['drawn_litres'], 25)
        self.assertEqual(current['external_calls'], 0)
        self.assertTrue(current['fuel_grade_allowlist_example_only'])
        self.assertIn('example', current['fuel_grade_allowlist_label'])
        self.assertIn('not real fuel-quality',
                      current['fuel_grade_allowlist_notice'].lower())


if __name__ == '__main__':
    unittest.main()
