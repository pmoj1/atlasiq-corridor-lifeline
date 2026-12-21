"""A351 deterministic synthetic tests for pilot tenant fuel supplier registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real supplier or
contact data, network, email/phone/SMS/webhook sending, provider, deployment,
secrets or package calls. Covers tenant-scoped fuel supplier records (name,
service-area allowlist, contact role labels only, capacity litres/day,
active/suspended lifecycle), per-tenant name/id uniqueness, strict tenant
isolation, injected clock/read-time evaluation, append-only audit history,
bounded counts and strict queries, secret/PII-free non-echoing errors, private
persistence/reopen, concurrency, and import/schema/commercial hygiene.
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

from corridor_lifeline import pilot_supplier_registry as suppliers

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
SECRET_MARKER = 'SYNTHETIC-A351-SECRET-MARKER-33'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
FIXED_ID_A = 'sup_' + 'a' * 24
FIXED_ID_B = 'sup_' + 'b' * 24
FIXED_ID_C = 'sup_' + 'c' * 24
DEFAULT_AREA = suppliers.EXAMPLE_SERVICE_AREA_ALLOWLIST[0]


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0

    def __call__(self, prefix):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        value = prefix + f'{self._index:024x}'
        self._index += 1
        return value


def iso(instant):
    return instant.isoformat(timespec='microseconds')


def valid_kwargs(**overrides):
    value = {
        'name': 'Synthetic Fuel Co',
        'service_areas': [DEFAULT_AREA],
        'contact_roles': ['dispatch'],
        'capacity_litres_per_day': 120000.0,
    }
    value.update(overrides)
    return value


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_context_aliases_allowlist(self):
        self.assertEqual(suppliers.SUPPLIER_ID_PREFIX, 'sup_')
        self.assertEqual(suppliers.LIFECYCLE_STATES, ('active', 'suspended'))
        self.assertEqual(suppliers.EVENT_ACTIONS, (
            'created', 'updated', 'suspended', 'reactivated'))
        self.assertEqual(suppliers.CONTACT_ROLE_LABELS, (
            'operations', 'dispatch', 'logistics', 'emergency', 'scheduling',
            'management', 'billing', 'other'))
        self.assertEqual(suppliers.EXAMPLE_SERVICE_AREA_ALLOWLIST, (
            'example-region-alpha', 'example-region-beta',
            'example-region-gamma'))
        self.assertEqual(suppliers.DEFAULT_MAX_SUPPLIERS_PER_TENANT, 500)
        self.assertEqual(suppliers.HARD_MAX_SUPPLIERS_PER_TENANT, 1000)
        self.assertIn('example-only-not-a-customer-commitment',
                      suppliers.EXAMPLE_ALLOWLIST_LABEL)
        self.assertIn('Synthetic example', suppliers.EXAMPLE_ALLOWLIST_NOTICE)
        self.assertIn('Caller-configured', suppliers.CUSTOM_ALLOWLIST_NOTICE)
        self.assertIs(suppliers.SupplierRegistry,
                      suppliers.PilotSupplierRegistry)
        self.assertIs(suppliers.FuelSupplierRegistry,
                      suppliers.PilotSupplierRegistry)

        store = suppliers.PilotSupplierRegistry(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(store.close)
        self.assertEqual(store.allowed_service_areas,
                         tuple(sorted(suppliers.EXAMPLE_SERVICE_AREA_ALLOWLIST)))
        self.assertTrue(store.allowlist_is_example)
        self.assertEqual(store.allowlist_label,
                         suppliers.EXAMPLE_ALLOWLIST_LABEL)
        self.assertEqual(store.allowlist_notice,
                         suppliers.EXAMPLE_ALLOWLIST_NOTICE)
        self.assertEqual(store.contact_role_labels,
                         suppliers.CONTACT_ROLE_LABELS)

        custom = suppliers.PilotSupplierRegistry(
            ':memory:', now=FakeClock(BASE),
            allowed_service_areas=['Zone-West', 'zone-east'],
            allowlist_label='synthetic-test-area-list')
        self.addCleanup(custom.close)
        self.assertEqual(custom.allowed_service_areas,
                         ('zone-east', 'zone-west'))
        self.assertFalse(custom.allowlist_is_example)
        self.assertEqual(custom.allowlist_label, 'synthetic-test-area-list')
        self.assertEqual(custom.allowlist_notice,
                         suppliers.CUSTOM_ALLOWLIST_NOTICE)
        with self.assertRaises(
                suppliers.SupplierServiceAreaNotAllowedError) as caught:
            custom.create_supplier(
                TENANT_A, **valid_kwargs(service_areas=[DEFAULT_AREA]))
        self.assertEqual(str(caught.exception),
                         'Service area is not in the configured allowlist')
        custom_rule = custom.create_supplier(
            TENANT_A, **valid_kwargs(service_areas=['zone-west']))
        self.assertEqual(custom_rule['service_areas'], ['zone-west'])
        self.assertFalse(
            custom_rule['service_area_allowlist_example_only'])
        self.assertEqual(custom_rule['service_area_allowlist_label'],
                         'synthetic-test-area-list')
        # Custom allowlist cannot claim the reserved example-only label.
        with self.assertRaises(suppliers.SupplierValidationError):
            suppliers.PilotSupplierRegistry(
                ':memory:', allowed_service_areas=['zone-east'],
                allowlist_label=suppliers.EXAMPLE_ALLOWLIST_LABEL)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(suppliers.SupplierValidationError):
                suppliers.PilotSupplierRegistry(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(suppliers.SupplierValidationError):
                suppliers.PilotSupplierRegistry(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 1001):
            with self.assertRaises(suppliers.SupplierValidationError):
                suppliers.PilotSupplierRegistry(
                    ':memory:', max_suppliers_per_tenant=bad_max)
        for bad_areas in (
                '', b'', {}, [], [''], ['bad area'], ['UPPER AREA'],
                ['token=' + SECRET_MARKER], [7],
                ['area-a', 'AREA-A']):
            with self.assertRaises(suppliers.SupplierValidationError) as caught:
                suppliers.PilotSupplierRegistry(
                    ':memory:', allowed_service_areas=bad_areas)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(suppliers.SupplierValidationError):
            suppliers.PilotSupplierRegistry(
                ':memory:', allowed_service_areas=[
                    f'area-{index}' for index in range(65)])
        for bad_label in ('', '   ', 7, 'bad\nlabel',
                          'token=' + SECRET_MARKER,
                          'x' * 101):
            with self.assertRaises(suppliers.SupplierValidationError) as caught:
                suppliers.PilotSupplierRegistry(
                    ':memory:', allowed_service_areas=['zone-east'],
                    allowlist_label=bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        limited = suppliers.PilotSupplierRegistry(
            ':memory:', now=FakeClock(BASE), max_suppliers_per_tenant=1)
        self.addCleanup(limited.close)
        self.assertEqual(limited.max_suppliers_per_tenant, 1)
        first = limited.create_supplier(
            TENANT_A, **valid_kwargs(name='First Supplier'))
        self.assertEqual(first['revision'], 1)
        with self.assertRaises(suppliers.SupplierLimitError) as caught:
            limited.create_supplier(
                TENANT_A, **valid_kwargs(name='Second Supplier'))
        self.assertEqual(str(caught.exception),
                         'Supplier limit reached for this tenant')
        self.assertEqual(len(limited.list_suppliers(TENANT_A)), 1)
        updated = limited.update_supplier(
            TENANT_A, first['supplier_id'],
            capacity_litres_per_day=125000)
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(len(limited.list_suppliers(TENANT_A)), 1)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-suppliers' / 'pilot.sqlite3'
            with suppliers.PilotSupplierRegistry(
                    path, now=FakeClock(BASE)) as disk:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                created = disk.create_supplier(
                    TENANT_A, **valid_kwargs())
                self.assertRegex(created['supplier_id'],
                                 suppliers.SUPPLIER_ID_PATTERN)
            disk.close()
            for call in (
                    lambda: disk.create_supplier(TENANT_A, **valid_kwargs()),
                    lambda: disk.get_supplier(TENANT_A, FIXED_ID_A),
                    lambda: disk.list_suppliers(TENANT_A),
                    lambda: disk.update_supplier(
                        TENANT_A, FIXED_ID_A,
                        capacity_litres_per_day=130000),
                    lambda: disk.suspend_supplier(TENANT_A, FIXED_ID_A),
                    lambda: disk.reactivate_supplier(TENANT_A, FIXED_ID_A),
                    lambda: disk.list_history(TENANT_A),
                    lambda: disk.list_audit(TENANT_A)):
                with self.assertRaises(
                        suppliers.SupplierStorageError) as caught:
                    call()
                self.assertEqual(str(caught.exception),
                                 'Supplier registry storage is closed')

        with suppliers.SupplierRegistry(
                ':memory:', now=lambda: BASE) as memory:
            alias_record = memory.create_supplier(
                TENANT_A, **valid_kwargs(name='Alias Supplier'))
            self.assertEqual(alias_record['name'], 'Alias Supplier')
        with self.assertRaises(suppliers.SupplierStorageError):
            memory.list_suppliers(TENANT_A)

        for bad_path in (123, '', '.', None):
            with self.assertRaises(
                    suppliers.SupplierStorageError) as caught:
                suppliers.PilotSupplierRegistry(bad_path)
            self.assertEqual(str(caught.exception),
                             'Supplier registry storage unavailable')
        with tempfile.TemporaryDirectory() as raw_tmp:
            directory_as_db = Path(raw_tmp) / 'is-a-directory'
            directory_as_db.mkdir()
            with self.assertRaises(suppliers.SupplierStorageError):
                suppliers.PilotSupplierRegistry(directory_as_db)
            symlink_path = Path(raw_tmp) / 'link.sqlite3'
            target = Path(raw_tmp) / 'target.sqlite3'
            target.write_text('', encoding='utf-8')
            try:
                symlink_path.symlink_to(target)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(suppliers.SupplierStorageError):
                    suppliers.PilotSupplierRegistry(symlink_path)

    def test_create_validation_secret_free_errors_and_name_uniqueness(self):
        store = suppliers.PilotSupplierRegistry(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       'ten\nb', 't' * 201, 7, []):
            with self.assertRaises(suppliers.SupplierValidationError):
                store.create_supplier(tenant, **valid_kwargs())
            with self.assertRaises(suppliers.SupplierValidationError):
                store.get_supplier(tenant, FIXED_ID_A)
            with self.assertRaises(suppliers.SupplierValidationError):
                store.list_suppliers(tenant)
            with self.assertRaises(suppliers.SupplierValidationError):
                store.list_history(tenant)
        for bad_id in (None, '', 'bad id', 'sup_SHORT', 7, [],
                       'sup_' + 'A' * 24, SECRET_MARKER):
            with self.assertRaises(suppliers.SupplierValidationError) as caught:
                store.get_supplier(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception),
                             'Supplier id is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            if bad_id is not None:
                with self.assertRaises(
                        suppliers.SupplierValidationError) as caught:
                    store.list_history(TENANT_A, bad_id)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertIsNone(store.get_supplier(TENANT_A, FIXED_ID_A))
        for call in (
                lambda: store.update_supplier(
                    TENANT_A, FIXED_ID_A, name='Changed'),
                lambda: store.suspend_supplier(TENANT_A, FIXED_ID_A),
                lambda: store.reactivate_supplier(TENANT_A, FIXED_ID_A),
                lambda: store.update_supplier(TENANT_B, FIXED_ID_A,
                                              name='Foreign'),
                lambda: store.suspend_supplier(TENANT_B, FIXED_ID_A)):
            with self.assertRaises(
                    suppliers.SupplierNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception), 'Supplier not found')

        for bad_name in (None, 7, [], '', '   ', 'x' * 161,
                         'bad\nname', 'del\x7fname',
                         'token=' + SECRET_MARKER,
                         'password: ' + SECRET_MARKER,
                         'sk-' + SECRET_MARKER):
            with self.assertRaises(suppliers.SupplierValidationError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(name=bad_name))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_areas in (
                None, 7, '', 'example-region-alpha', b'x', {}, [],
                ['unknown-region'], ['bad area'], ['token=' + SECRET_MARKER],
                ['example-region-alpha', 'EXAMPLE-REGION-ALPHA'],
                [f'area-{index}' for index in range(33)]):
            with self.assertRaises(suppliers.SupplierRegistryError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(service_areas=bad_areas))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_roles in (
                None, 7, '', 'dispatch', b'x', {}, [], ['unknown'],
                ['ops@example.com'], ['+61400000000'],
                ['token=' + SECRET_MARKER],
                ['dispatch', 'DISPATCH'],
                ['dispatch'] * 9):
            with self.assertRaises(suppliers.SupplierValidationError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(contact_roles=bad_roles))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_capacity in (
                None, True, False, '100', [], {}, 0, -1, math.nan, math.inf,
                -math.inf, 1e13):
            with self.assertRaises(suppliers.SupplierValidationError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(
                        capacity_litres_per_day=bad_capacity))
            self.assertEqual(
                str(caught.exception),
                'capacity_litres_per_day must be a positive finite number')
        for bad_actor in (1, [], '', '   ', 'x' * 255, 'bad\nactor'):
            with self.assertRaises(suppliers.SupplierValidationError):
                store.create_supplier(
                    TENANT_A, **valid_kwargs(actor=bad_actor))
        # Contact-detail / credential extra fields are refused without echo.
        for extra_field in ('email', 'phone', 'contact_email', 'contact_name',
                            'contact_phone', 'address', 'api_key', 'password',
                            'secret', 'token', 'credentials'):
            with self.assertRaises(
                    suppliers.SupplierValidationError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(
                        **{extra_field: SECRET_MARKER}))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(suppliers.SupplierValidationError) as caught:
            store.create_supplier(
                TENANT_A, **valid_kwargs(
                    name='bad\n' + SECRET_MARKER))
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.list_suppliers(TENANT_A), [])
        self.assertEqual(store.list_history(TENANT_A), [])

        # Valid creation trims/normalizes name, areas, roles and positive cap.
        created = store.create_supplier(
            TENANT_A, name='  Synthetic Fuel Co  ',
            service_areas=['example-region-beta', 'EXAMPLE-REGION-ALPHA'],
            contact_roles=[' Dispatch ', 'emergency'],
            capacity_litres_per_day=120000.0)
        self.assertEqual(created['name'], 'Synthetic Fuel Co')
        self.assertEqual(created['service_areas'], [
            'example-region-alpha', 'example-region-beta'])
        self.assertEqual(created['contact_roles'], ['dispatch', 'emergency'])
        self.assertEqual(created['capacity_litres_per_day'], 120000)
        self.assertEqual(created['status'], 'active')
        self.assertTrue(created['is_active'])
        self.assertFalse(created['is_suspended'])
        self.assertFalse(created['contact_details_stored'])
        self.assertEqual(created['external_calls'], 0)
        # 160-character name boundary accepted.
        long_valid = store.create_supplier(
            TENANT_A, **valid_kwargs(name='N' * 160))
        self.assertEqual(len(long_valid['name']), 160)
        # Duplicate normalized tenant name conflicts; no history row appended.
        events_before = len(store.list_history(TENANT_A))
        for duplicate in (
                'Synthetic Fuel Co', ' synthetic   fuel co ',
                'SYNTHETIC FUEL CO'):
            with self.assertRaises(
                    suppliers.SupplierConflictError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(name=duplicate))
            self.assertEqual(str(caught.exception),
                             'Supplier name already exists in this tenant')
        self.assertEqual(len(store.list_history(TENANT_A)), events_before)
        self.assertEqual(len(store.list_suppliers(TENANT_A)), 2)
        # Same name may exist independently in another tenant.
        other = store.create_supplier(
            TENANT_B, **valid_kwargs(name='Synthetic Fuel Co'))
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(store.list_history(TENANT_B)), 1)


class SupplierLifecycleAuditTests(unittest.TestCase):
    def test_create_update_lifecycle_audit_and_triggers(self):
        clock = FakeClock(BASE)
        store = suppliers.PilotSupplierRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        created = store.create_supplier(
            TENANT_A, name='  Synthetic Fuel Co  ',
            service_areas=['example-region-beta', 'example-region-alpha'],
            contact_roles=['Dispatch', 'emergency'],
            capacity_litres_per_day=120000.0, actor='alice')
        self.assertEqual(created, {
            'tenant_id': TENANT_A,
            'supplier_id': 'sup_' + '0' * 24,
            'name': 'Synthetic Fuel Co',
            'service_areas': [
                'example-region-alpha', 'example-region-beta'],
            'contact_roles': ['dispatch', 'emergency'],
            'capacity_litres_per_day': 120000,
            'status': 'active',
            'is_active': True,
            'is_suspended': False,
            'revision': 1,
            'created_by': 'alice',
            'created_at': '2026-12-21T00:00:00.000000+00:00',
            'updated_by': 'alice',
            'updated_at': '2026-12-21T00:00:00.000000+00:00',
            'suspended_by': None,
            'suspended_at': None,
            'reactivated_by': None,
            'reactivated_at': None,
            'service_area_allowlist_example_only': True,
            'service_area_allowlist_label':
                suppliers.EXAMPLE_ALLOWLIST_LABEL,
            'service_area_allowlist_notice':
                suppliers.EXAMPLE_ALLOWLIST_NOTICE,
            'contact_details_stored': False,
            'external_calls': 0,
        })
        self.assertEqual(store.get_supplier(TENANT_A, created['supplier_id']),
                         created)
        self.assertIsNone(store.get_supplier(TENANT_B, created['supplier_id']))
        history = store.list_history(TENANT_A)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['action'], 'created')
        self.assertEqual(history[0]['actor'], 'alice')
        self.assertEqual(history[0]['supplier_id'], created['supplier_id'])
        self.assertEqual(history[0]['at'], iso(BASE))
        self.assertEqual(history[0]['detail'], {
            'name': 'Synthetic Fuel Co',
            'service_areas': [
                'example-region-alpha', 'example-region-beta'],
            'contact_roles': ['dispatch', 'emergency'],
            'capacity_litres_per_day': 120000,
            'status': 'active',
            'revision': 1,
            'contact_details_stored': False,
        })

        # Exact same value / no fields is a fixed validation error, no history.
        with self.assertRaises(
                suppliers.SupplierValidationError) as caught:
            store.update_supplier(
                TENANT_A, created['supplier_id'],
                capacity_litres_per_day=120000.0)
        self.assertEqual(str(caught.exception),
                         'Supplier update must change at least one field')
        with self.assertRaises(
                suppliers.SupplierValidationError) as caught:
            store.update_supplier(TENANT_A, created['supplier_id'])
        self.assertEqual(str(caught.exception),
                         'Supplier update must change at least one field')
        self.assertEqual(len(store.list_history(TENANT_A)), 1)

        # Multi-field update increments revision and records safe before/after.
        clock.value = BASE + 10 * SECOND
        updated = store.update_supplier(
            TENANT_A, created['supplier_id'], actor='bob',
            name='  Beta Fuel  ',
            service_areas=['example-region-gamma'],
            contact_roles=['management', 'scheduling'],
            capacity_litres_per_day=150000.5,
            reason='Synthetic capacity refresh')
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['name'], 'Beta Fuel')
        self.assertEqual(updated['service_areas'], ['example-region-gamma'])
        self.assertEqual(updated['contact_roles'],
                         ['management', 'scheduling'])
        self.assertEqual(updated['capacity_litres_per_day'], 150000.5)
        self.assertEqual(updated['updated_by'], 'bob')
        self.assertEqual(updated['updated_at'], iso(BASE + 10 * SECOND))
        self.assertEqual(updated['created_at'], created['created_at'])
        self.assertEqual(updated['status'], 'active')
        update_event = store.list_history(TENANT_A)[-1]
        self.assertEqual(update_event['action'], 'updated')
        self.assertEqual(update_event['actor'], 'bob')
        self.assertEqual(update_event['detail'], {
            'changes': {
                'name': {'from': 'Synthetic Fuel Co', 'to': 'Beta Fuel'},
                'service_areas': {
                    'from': ['example-region-alpha', 'example-region-beta'],
                    'to': ['example-region-gamma'],
                },
                'contact_roles': {
                    'from': ['dispatch', 'emergency'],
                    'to': ['management', 'scheduling'],
                },
                'capacity_litres_per_day': {
                    'from': 120000, 'to': 150000.5},
            },
            'reason': 'Synthetic capacity refresh',
            'revision': 2,
        })

        # Suspend/reactivate lifecycle with audit snapshots and repeated-state
        # conflicts; records are retained (no delete API).
        self.assertFalse(hasattr(store, 'delete_supplier'))
        clock.value = BASE + 20 * SECOND
        suspended = store.suspend_supplier(
            TENANT_A, created['supplier_id'], actor='carol',
            reason='Synthetic compliance pause')
        self.assertEqual(suspended['status'], 'suspended')
        self.assertFalse(suspended['is_active'])
        self.assertTrue(suspended['is_suspended'])
        self.assertEqual(suspended['revision'], 3)
        self.assertEqual(suspended['suspended_by'], 'carol')
        self.assertEqual(suspended['suspended_at'], iso(BASE + 20 * SECOND))
        self.assertEqual(suspended['updated_by'], 'carol')
        self.assertEqual(suspended['updated_at'], iso(BASE + 20 * SECOND))
        with self.assertRaises(suppliers.SupplierStateError) as caught:
            store.suspend_supplier(TENANT_A, created['supplier_id'])
        self.assertEqual(str(caught.exception),
                         'Supplier is already suspended')
        clock.value = BASE + 30 * SECOND
        reactivated = store.reactivate_supplier(
            TENANT_A, created['supplier_id'], actor='dave',
            reason='Review complete')
        self.assertEqual(reactivated['status'], 'active')
        self.assertTrue(reactivated['is_active'])
        self.assertFalse(reactivated['is_suspended'])
        self.assertEqual(reactivated['revision'], 4)
        self.assertEqual(reactivated['reactivated_by'], 'dave')
        self.assertEqual(reactivated['reactivated_at'],
                         iso(BASE + 30 * SECOND))
        # Prior suspension metadata retained as latest suspension details.
        self.assertEqual(reactivated['suspended_by'], 'carol')
        self.assertEqual(reactivated['suspended_at'], iso(BASE + 20 * SECOND))
        with self.assertRaises(suppliers.SupplierStateError) as caught:
            store.reactivate_supplier(TENANT_A, created['supplier_id'])
        self.assertEqual(str(caught.exception),
                         'Supplier is already active')
        # Metadata updates are allowed while suspended without changing state.
        clock.value = BASE + 40 * SECOND
        suspended2 = store.suspend_supplier(
            TENANT_A, created['supplier_id'], actor='erin')
        self.assertEqual(suspended2['revision'], 5)
        clock.value = BASE + 45 * SECOND
        suspended_updated = store.update_supplier(
            TENANT_A, created['supplier_id'], actor='frank',
            contact_roles=['operations', 'other'])
        self.assertEqual(suspended_updated['revision'], 6)
        self.assertEqual(suspended_updated['status'], 'suspended')
        self.assertEqual(suspended_updated['contact_roles'],
                         ['operations', 'other'])
        self.assertEqual(suspended_updated['updated_at'],
                         iso(BASE + 45 * SECOND))
        clock.value = BASE + 50 * SECOND
        final = store.reactivate_supplier(
            TENANT_A, created['supplier_id'], actor='grace')
        self.assertEqual(final['revision'], 7)
        self.assertEqual(final['status'], 'active')
        history = store.list_history(TENANT_A, created['supplier_id'])
        self.assertEqual([item['action'] for item in history], [
            'created', 'updated', 'suspended', 'reactivated', 'suspended',
            'updated', 'reactivated'])
        self.assertEqual([item['actor'] for item in history], [
            'alice', 'bob', 'carol', 'dave', 'erin', 'frank', 'grace'])
        self.assertEqual([item['event_id'] for item in history],
                         [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(history[2]['detail'], {
            'from_status': 'active', 'to_status': 'suspended',
            'reason': 'Synthetic compliance pause', 'revision': 3})
        self.assertEqual(history[3]['detail'], {
            'from_status': 'suspended', 'to_status': 'active',
            'reason': 'Review complete', 'revision': 4})
        self.assertEqual(history[5]['detail'], {
            'changes': {
                'contact_roles': {
                    'from': ['management', 'scheduling'],
                    'to': ['operations', 'other'],
                },
            },
            'reason': None,
            'revision': 6,
        })

        # Missing/foreign mutations are generic not-found.
        for call in (
                lambda: store.update_supplier(
                    TENANT_A, FIXED_ID_C, name='Nope'),
                lambda: store.suspend_supplier(TENANT_A, FIXED_ID_C),
                lambda: store.reactivate_supplier(TENANT_A, FIXED_ID_C)):
            with self.assertRaises(
                    suppliers.SupplierNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception), 'Supplier not found')
        # Update name conflict with a second supplier is rolled back.
        second = store.create_supplier(
            TENANT_B, **valid_kwargs(name='Other Fuel'))
        with self.assertRaises(suppliers.SupplierConflictError) as caught:
            store.create_supplier(
                TENANT_B, **valid_kwargs(name='Other Fuel'))
        self.assertEqual(str(caught.exception),
                         'Supplier name already exists in this tenant')
        # Move second supplier to tenant B name conflict via update in same
        # tenant? create another in B then attempt duplicate rename.
        second_b = store.create_supplier(
            TENANT_B, **valid_kwargs(name='Second Beta'))
        history_b_before = store.list_history(TENANT_B)
        with self.assertRaises(suppliers.SupplierConflictError) as caught:
            store.update_supplier(
                TENANT_B, second_b['supplier_id'], name=' other   fuel ')
        self.assertEqual(str(caught.exception),
                         'Supplier name already exists in this tenant')
        self.assertEqual(store.get_supplier(
            TENANT_B, second_b['supplier_id'])['name'], 'Second Beta')
        self.assertEqual(store.list_history(TENANT_B), history_b_before)
        self.assertNotEqual(second['supplier_id'], second_b['supplier_id'])

        # SQLite guards: retention, immutable fields, illegal transitions and
        # append-only event rows.
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_supplier_registry_suppliers'
                ' WHERE tenant_id=? AND supplier_id=?',
                (TENANT_A, created['supplier_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_supplier_registry_suppliers'
                ' SET supplier_id=?, revision=8'
                ' WHERE tenant_id=? AND supplier_id=?',
                (FIXED_ID_C, TENANT_A, created['supplier_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_supplier_registry_suppliers'
                ' SET revision=7'
                ' WHERE tenant_id=? AND supplier_id=?',
                (TENANT_A, created['supplier_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_supplier_registry_suppliers'
                " SET status='active', revision=8"
                ' WHERE tenant_id=? AND supplier_id=?',
                (TENANT_A, created['supplier_id']))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'UPDATE pilot_supplier_registry_events SET actor=?'
                ' WHERE event_id=1', ('mallory',))
        store._db.rollback()
        with self.assertRaises(sqlite3.Error):
            store._db.execute(
                'DELETE FROM pilot_supplier_registry_events WHERE event_id=1')
        store._db.rollback()
        self.assertEqual(store.get_supplier(
            TENANT_A, created['supplier_id']), final)
        self.assertEqual(store.list_history(TENANT_A), history)

    def test_update_and_transition_validation_secret_free_no_mutation(self):
        store = suppliers.PilotSupplierRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)
        created = store.create_supplier(
            TENANT_A, **valid_kwargs(actor='alice'))
        history_before = store.list_history(TENANT_A)
        for call in (
                lambda: store.update_supplier(
                    TENANT_A, created['supplier_id'],
                    name='token=' + SECRET_MARKER),
                lambda: store.update_supplier(
                    TENANT_A, created['supplier_id'],
                    service_areas=['not-allowed']),
                lambda: store.update_supplier(
                    TENANT_A, created['supplier_id'],
                    contact_roles=['ops@example.com']),
                lambda: store.update_supplier(
                    TENANT_A, created['supplier_id'],
                    capacity_litres_per_day=0),
                lambda: store.update_supplier(
                    TENANT_A, created['supplier_id'],
                    capacity_litres_per_day=120000,
                    reason='password=' + SECRET_MARKER),
                lambda: store.update_supplier(
                    TENANT_A, created['supplier_id'],
                    capacity_litres_per_day=130000,
                    actor='bad\nactor'),
                lambda: store.update_supplier(
                    TENANT_A, created['supplier_id'],
                    capacity_litres_per_day=130000,
                    email=SECRET_MARKER),
                lambda: store.update_supplier(
                    TENANT_A, created['supplier_id'], reason='only reason')):
            with self.assertRaises(suppliers.SupplierRegistryError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(suppliers.SupplierValidationError):
            store.suspend_supplier(
                TENANT_A, created['supplier_id'],
                reason='x' * 501)
        with self.assertRaises(suppliers.SupplierValidationError):
            store.suspend_supplier(
                TENANT_A, created['supplier_id'], actor='x' * 255)
        with self.assertRaises(suppliers.SupplierValidationError) as caught:
            store.suspend_supplier(
                TENANT_A, created['supplier_id'], phone=SECRET_MARKER)
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertEqual(store.get_supplier(TENANT_A, created['supplier_id']),
                         created)
        self.assertEqual(store.list_history(TENANT_A), history_before)
        suspended = store.suspend_supplier(
            TENANT_A, created['supplier_id'])
        self.assertEqual(suspended['status'], 'suspended')
        with self.assertRaises(suppliers.SupplierValidationError) as caught:
            store.reactivate_supplier(
                TENANT_A, created['supplier_id'], email=SECRET_MARKER)
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.get_supplier(TENANT_A, created['supplier_id']),
                         suspended)
        self.assertEqual(len(store.list_history(TENANT_A)), 2)

    def test_tenant_isolation_filters_history_redaction_and_pagination(self):
        clock = FakeClock(BASE)
        store = suppliers.PilotSupplierRegistry(
            ':memory:', now=clock,
            id_generator=DeterministicIds([
                FIXED_ID_A, FIXED_ID_A, FIXED_ID_B, FIXED_ID_C]))
        self.addCleanup(store.close)
        # Same supplier_id and name in two tenants are independent records.
        a = store.create_supplier(
            TENANT_A, name='Shared Fuel', service_areas=['example-region-alpha'],
            contact_roles=['dispatch'], capacity_litres_per_day=100000,
            actor='token=' + SECRET_MARKER)
        b = store.create_supplier(
            TENANT_B, name='Shared Fuel', service_areas=['example-region-beta'],
            contact_roles=['billing'], capacity_litres_per_day=200000)
        a2 = store.create_supplier(
            TENANT_A, name='Second Supplier',
            service_areas=['example-region-beta'],
            contact_roles=['management'], capacity_litres_per_day=300000)
        self.assertEqual(a['supplier_id'], FIXED_ID_A)
        self.assertEqual(b['supplier_id'], FIXED_ID_A)
        self.assertEqual(a2['supplier_id'], FIXED_ID_B)
        self.assertEqual(store.get_supplier(TENANT_A, FIXED_ID_A), a)
        self.assertEqual(store.get_supplier(TENANT_B, FIXED_ID_A), b)
        self.assertIsNone(store.get_supplier('tenant_gamma', FIXED_ID_A))
        self.assertIsNone(store.get_supplier(TENANT_B, FIXED_ID_B))
        self.assertEqual(a2['service_areas'], ['example-region-beta'])
        self.assertEqual(len(store.list_suppliers(TENANT_A)), 2)
        self.assertEqual(len(store.list_suppliers(TENANT_B)), 1)
        # Secret-like actor redacted; no marker in history JSON.
        event_a = store.list_history(TENANT_A, FIXED_ID_A)[0]
        self.assertEqual(event_a['actor'], suppliers.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(event_a, sort_keys=True))
        self.assertEqual(store.get_supplier(TENANT_B, FIXED_ID_A), b)

        # Suspending/updating tenant A same id never changes tenant B record.
        clock.value = BASE + 10 * SECOND
        suspended_a = store.suspend_supplier(
            TENANT_A, FIXED_ID_A, actor='operator',
            reason='Synthetic alpha pause')
        self.assertEqual(suspended_a['revision'], 2)
        self.assertEqual(store.get_supplier(TENANT_B, FIXED_ID_A), b)
        self.assertEqual(store.list_history(TENANT_B),
                         [{**event_a, 'event_id': 2,
                           'tenant_id': TENANT_B, 'supplier_id': FIXED_ID_A,
                           'action': 'created', 'actor': 'system',
                           'at': iso(BASE), 'detail': {
                               'name': 'Shared Fuel',
                               'service_areas': ['example-region-beta'],
                               'contact_roles': ['billing'],
                               'capacity_litres_per_day': 200000,
                               'status': 'active', 'revision': 1,
                               'contact_details_stored': False}}])
        # Filters and deterministic name-key ordering.
        self.assertEqual(
            [item['supplier_id'] for item in
             store.list_suppliers(TENANT_A)],
            [FIXED_ID_B, FIXED_ID_A])  # second before shared
        self.assertEqual(
            [item['supplier_id'] for item in
             store.list_suppliers(TENANT_A, status='suspended')],
            [FIXED_ID_A])
        self.assertEqual(
            [item['supplier_id'] for item in
             store.list_suppliers(TENANT_A, status='active')],
            [FIXED_ID_B])
        self.assertEqual(
            [item['supplier_id'] for item in
             store.list_suppliers(
                 TENANT_A, service_area='example-region-beta')],
            [FIXED_ID_B])
        self.assertEqual(
            [item['supplier_id'] for item in
             store.list_suppliers(
                 TENANT_A, status='active',
                 service_area='example-region-alpha')],
            [])
        self.assertEqual(
            [item['supplier_id'] for item in
             store.list_suppliers(TENANT_A, limit=1, offset=1)],
            [FIXED_ID_A])
        for bad_status in ('deleted', '', 'ACTIVE', 7):
            with self.assertRaises(suppliers.SupplierValidationError):
                store.list_suppliers(TENANT_A, status=bad_status)
        with self.assertRaises(
                suppliers.SupplierServiceAreaNotAllowedError):
            store.list_suppliers(TENANT_A, service_area='not-allowed')
        with self.assertRaises(suppliers.SupplierValidationError):
            store.list_suppliers(TENANT_A, service_area='bad area')
        for bad_limit in (0, 501, True, 1.5, '2'):
            with self.assertRaises(suppliers.SupplierValidationError):
                store.list_suppliers(TENANT_A, limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(suppliers.SupplierValidationError):
                store.list_suppliers(TENANT_A, offset=bad_offset)
        for bad_limit in (0, 501, True, 1.5, '2'):
            with self.assertRaises(suppliers.SupplierValidationError):
                store.list_history(TENANT_A, limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(suppliers.SupplierValidationError):
                store.list_history(TENANT_A, offset=bad_offset)
        for bad_action in ('deleted', '', 'CREATED', 7, SECRET_MARKER):
            with self.assertRaises(
                    suppliers.SupplierValidationError) as caught:
                store.list_history(TENANT_A, action=bad_action)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        history_a = store.list_history(TENANT_A)
        self.assertEqual(len(history_a), 3)
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in history_a))
        self.assertEqual(store.list_audit(TENANT_A), history_a)
        self.assertEqual([item['action'] for item in
                          store.list_history(TENANT_A, FIXED_ID_A)],
                         ['created', 'suspended'])
        self.assertEqual(store.list_history(
            TENANT_A, action='suspended')[0]['supplier_id'], FIXED_ID_A)
        self.assertEqual(store.list_history(
            TENANT_A, limit=1, offset=1)[0]['event_id'],
            history_a[1]['event_id'])
        self.assertEqual([item['action'] for item in
                          store.list_history(TENANT_B)], ['created'])
        self.assertEqual(store.list_history(TENANT_B, FIXED_ID_B), [])
        self.assertEqual(store.list_history('tenant_gamma'), [])
        self.assertEqual(store.list_audit('tenant_gamma'), [])

        # History and records contain no marker and no contact-detail values.
        blob = json.dumps({
            'suppliers_a': store.list_suppliers(TENANT_A),
            'suppliers_b': store.list_suppliers(TENANT_B),
            'history_a': history_a,
            'history_b': store.list_history(TENANT_B),
        }, sort_keys=True, allow_nan=False)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertNotIn('@example.', blob)
        self.assertNotIn('contact_email', blob)

        # Reusing name/ID in another tenant remains independent; update in A
        # to a new name leaves B untouched and name uniqueness per tenant works.
        clock.value = BASE + 20 * SECOND
        renamed_a = store.update_supplier(
            TENANT_A, FIXED_ID_A, name='Shared Fuel Renamed')
        self.assertEqual(renamed_a['revision'], 3)
        self.assertEqual(store.get_supplier(TENANT_B, FIXED_ID_A), b)
        # Tenant B can keep its own Shared Fuel name; tenant A can reuse old
        # name for another new supplier only after its rename.
        old_name_reused = store.create_supplier(
            TENANT_A, name='Shared Fuel', service_areas=['example-region-gamma'],
            contact_roles=['other'], capacity_litres_per_day=50000)
        self.assertEqual(old_name_reused['supplier_id'], FIXED_ID_C)
        self.assertEqual(old_name_reused['tenant_id'], TENANT_A)
        self.assertEqual(store.get_supplier(TENANT_B, FIXED_ID_A)['name'],
                         'Shared Fuel')
        # Cross-tenant missing id operations never mutate other tenant.
        with self.assertRaises(suppliers.SupplierNotFoundError):
            store.suspend_supplier(TENANT_B, FIXED_ID_B)
        self.assertEqual(store.get_supplier(TENANT_B, FIXED_ID_A), b)


class PersistenceConcurrencyHygieneTests(unittest.TestCase):
    def test_persistence_reopen_schema_raw_bytes_closed_and_triggers(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-supplier-policy' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = suppliers.PilotSupplierRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            created = store.create_supplier(
                TENANT_A, name='Synthetic Depot Fuel',
                service_areas=['example-region-alpha', 'example-region-beta'],
                contact_roles=['dispatch', 'logistics'],
                capacity_litres_per_day=42000.5, actor='ops')
            clock.value = BASE + 10 * SECOND
            updated = store.update_supplier(
                TENANT_A, created['supplier_id'],
                capacity_litres_per_day=50000, actor='token=' + SECRET_MARKER)
            self.assertEqual(updated['revision'], 2)
            clock.value = BASE + 20 * SECOND
            suspended = store.suspend_supplier(
                TENANT_A, created['supplier_id'],
                actor='password=' + SECRET_MARKER,
                reason='Synthetic maintenance')
            self.assertEqual(suspended['revision'], 3)
            self.assertEqual(suspended['suspended_by'], suppliers.REDACTED)
            history_before = store.list_history(TENANT_A)
            self.assertEqual(len(history_before), 3)
            self.assertEqual([item['action'] for item in history_before],
                             ['created', 'updated', 'suspended'])
            self.assertEqual([item['actor'] for item in history_before],
                             ['ops', suppliers.REDACTED, suppliers.REDACTED])

            # Rejected secret/contact inputs leave no marker in DB bytes.
            with self.assertRaises(suppliers.SupplierSecretError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(
                        name='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    suppliers.SupplierValidationError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(
                        contact_roles=['token=' + SECRET_MARKER]))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    suppliers.SupplierValidationError) as caught:
                store.create_supplier(
                    TENANT_A, **valid_kwargs(
                        email=SECRET_MARKER))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A), history_before)

            columns = set()
            for table in (suppliers.SUPPLIERS_TABLE, suppliers.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in ('secret', 'credential', 'password', 'token',
                              'cookie', 'authorization', 'api_key', 'header',
                              'forwarded', 'email', 'phone', 'address',
                              'contact_name', 'contact_email', 'notes'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'supplier_id', 'name', 'name_key',
                'service_areas', 'contact_roles', 'capacity_litres_per_day',
                'status', 'revision', 'created_by', 'created_at', 'updated_by',
                'updated_at', 'suspended_by', 'suspended_at',
                'reactivated_by', 'reactivated_at', 'event_id', 'action',
                'actor', 'at', 'detail',
            })
            # Raw database contains no secret marker and no contact details.
            raw_before = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'), raw_before)
            self.assertNotIn(b'@example.', raw_before)

            store.close()
            store.close()
            reopened = suppliers.PilotSupplierRegistry(
                path, now=lambda: BASE + 30 * SECOND)
            self.addCleanup(reopened.close)
            persisted = reopened.get_supplier(
                TENANT_A, created['supplier_id'])
            self.assertEqual(persisted, suspended)
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_before)
            # Reopen continues revision/lifecycle and appends after persisted
            # history; append-only triggers survive reopen.
            reactivated = reopened.reactivate_supplier(
                TENANT_A, created['supplier_id'], actor='ops',
                reason='Review complete')
            self.assertEqual(reactivated['revision'], 4)
            self.assertTrue(reactivated['is_active'])
            self.assertEqual(reactivated['reactivated_at'],
                             iso(BASE + 30 * SECOND))
            history_after = reopened.list_history(TENANT_A)
            self.assertEqual(len(history_after), 4)
            self.assertEqual(history_after[-1]['action'], 'reactivated')
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_supplier_registry_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_supplier_registry_events'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_supplier_registry_suppliers'
                    ' WHERE tenant_id=? AND supplier_id=?',
                    (TENANT_A, created['supplier_id']))
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A), history_after)
            self.assertEqual(reopened.get_supplier(
                TENANT_A, created['supplier_id']), reactivated)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

    def test_concurrent_duplicate_create_limit_and_updates_serialize(self):
        store = suppliers.PilotSupplierRegistry(
            ':memory:', now=FakeClock(BASE), max_suppliers_per_tenant=3)
        self.addCleanup(store.close)

        def create(tenant, name):
            return store.create_supplier(
                tenant, **valid_kwargs(name=name))

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(create, TENANT_A, f'Supplier {index}')
                       for index in range(8)]
            successes = 0
            limit_errors = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except suppliers.SupplierLimitError:
                    limit_errors += 1
        self.assertEqual((successes, limit_errors), (3, 5))
        self.assertEqual(len(store.list_suppliers(TENANT_A)), 3)
        self.assertEqual(len(store.list_history(
            TENANT_A, action='created')), 3)
        self.assertEqual(len(store.list_history(TENANT_A)), 3)

        # Duplicate name race in another tenant serializes to exactly one row.
        with ThreadPoolExecutor(max_workers=8) as pool:
            race_futures = [pool.submit(
                create, TENANT_B, 'Race Fuel') for _ in range(12)]
            race_successes = 0
            conflicts = 0
            for future in race_futures:
                try:
                    future.result()
                    race_successes += 1
                except suppliers.SupplierConflictError:
                    conflicts += 1
        self.assertEqual((race_successes, conflicts), (1, 11))
        self.assertEqual(len(store.list_suppliers(TENANT_B)), 1)
        self.assertEqual(len(store.list_history(TENANT_B)), 1)

        # Concurrent distinct capacity updates all change revision exactly once.
        supplier_b = store.list_suppliers(TENANT_B)[0]

        def update(index):
            return store.update_supplier(
                TENANT_B, supplier_b['supplier_id'], actor=f'worker-{index}',
                capacity_litres_per_day=2000 + index)

        with ThreadPoolExecutor(max_workers=8) as pool:
            updated_results = list(pool.map(update, range(12)))
        self.assertEqual(len(updated_results), 12)
        final = store.get_supplier(TENANT_B, supplier_b['supplier_id'])
        self.assertEqual(final['revision'], 13)
        self.assertIn(final['capacity_litres_per_day'],
                      {2000 + index for index in range(12)})
        history_b = store.list_history(TENANT_B)
        self.assertEqual(len(history_b), 1 + 12)
        self.assertEqual(
            [item['action'] for item in history_b].count('updated'), 12)
        self.assertEqual(len(store.list_history(TENANT_A)), 3)

    def test_clock_formats_import_schema_and_commercial_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = suppliers.PilotSupplierRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        self.assertEqual(aware.create_supplier(
            TENANT_A, **valid_kwargs())['created_at'], iso(BASE))
        epoch = suppliers.PilotSupplierRegistry(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_supplier(
            TENANT_A, **valid_kwargs())['updated_at'], iso(BASE))
        iso_clock = suppliers.PilotSupplierRegistry(
            ':memory:', now=lambda: '2026-12-21T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_supplier(
            TENANT_A, **valid_kwargs())['updated_at'], iso(BASE))
        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 21),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = suppliers.PilotSupplierRegistry(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(suppliers.SupplierValidationError) as caught:
                bad_store.create_supplier(TENANT_A, **valid_kwargs())
            self.assertEqual(str(caught.exception),
                             'Supplier registry clock is invalid')
            self.assertEqual(bad_store.list_suppliers(TENANT_A), [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = suppliers.PilotSupplierRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(suppliers.SupplierValidationError) as caught:
            raising.create_supplier(TENANT_A, **valid_kwargs())
        self.assertEqual(str(caught.exception),
                         'Supplier registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Explicit aware at overrides a bad clock; naive/bad/marker fails clean.
        override = suppliers.PilotSupplierRegistry(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(override.close)
        first = override.create_supplier(
            TENANT_A, **valid_kwargs(name='First'))
        created_at = override.create_supplier(
            TENANT_B, **valid_kwargs(name='Second'),
            at=(BASE + 5 * SECOND).astimezone(plus8))
        self.assertEqual(created_at['created_at'], iso(BASE + 5 * SECOND))
        override._now = FakeClock('bad clock value')
        moved = override.update_supplier(
            TENANT_A, first['supplier_id'], capacity_litres_per_day=130000,
            at=(BASE + 10 * SECOND).astimezone(plus8))
        self.assertEqual(moved['updated_at'], iso(BASE + 10 * SECOND))
        history_before = override.list_history(TENANT_A)
        for bad_at in ('bad', datetime(2026, 12, 21), True, [],
                       SECRET_MARKER, '2026-12-21T00:00:00'):
            with self.assertRaises(
                    suppliers.SupplierValidationError) as caught:
                override.update_supplier(
                    TENANT_A, first['supplier_id'],
                    capacity_litres_per_day=140000, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(override.list_history(TENANT_A), history_before)

        source = Path(suppliers.__file__).read_text(encoding='utf-8')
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

        # Public JSON is strict-safe; role labels only, no contact or pricing
        # commitment metadata invented beyond the honest example notice.
        store = suppliers.PilotSupplierRegistry(
            ':memory:', now=lambda: BASE)
        self.addCleanup(store.close)
        record = store.create_supplier(
            TENANT_A, **valid_kwargs(contact_roles=['dispatch', 'operations']))
        result = {'supplier': record,
                  'history': store.list_history(TENANT_A)}
        blob = json.dumps(result, sort_keys=True, allow_nan=False).lower()
        for marker in ('price', 'pricing', 'currency', 'invoice', 'payment',
                       'revenue', '$', 'usd', 'cost_per', 'lead_time'):
            self.assertNotIn(marker, blob)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertEqual(record['contact_details_stored'], False)
        self.assertEqual(record['external_calls'], 0)
        self.assertEqual(record['contact_roles'], ['dispatch', 'operations'])
        self.assertEqual(record['service_area_allowlist_example_only'], True)
        self.assertIn('example', record['service_area_allowlist_label'])
        self.assertIn('not real regions',
                      record['service_area_allowlist_notice'].lower())


if __name__ == '__main__':
    unittest.main()
