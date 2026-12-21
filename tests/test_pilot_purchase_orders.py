"""A359 deterministic synthetic tests for pilot tenant purchase-order registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real orders,
suppliers, customers, prices, network, email, provider, deployment, secrets or
package calls. Covers tenant-scoped fuel purchase orders (supplier label,
contract label, positive integer litres ordered, requested delivery date,
draft/approved/partially_received/received/cancelled lifecycle, receipt
recording constrained by ordered litres, overdue detection with injected
clock), per-tenant create/receipt idempotency, strict tenant isolation,
append-only audit history, bounded counts/queries, secret-free non-echoing
errors, private persistence/reopen, concurrency, and import/schema/commercial
hygiene.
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

from corridor_lifeline import pilot_purchase_orders as orders

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
HOUR = timedelta(hours=1)
SECRET_MARKER = 'SYNTHETIC-A359-SECRET-MARKER-47'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
PO_A = 'po_' + 'a' * 24
PO_B = 'po_' + 'b' * 24
PO_C = 'po_' + 'c' * 24
RCP_A = 'rcp_' + 'a' * 24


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


def order_payload(**overrides):
    value = {
        'supplier_label': 'Synthetic Supplier A',
        'contract_label': 'Synthetic Contract 2026',
        'litres_ordered': 100,
        'requested_delivery_date': '2026-12-25',
    }
    value.update(overrides)
    return value


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_context_aliases_bounds(self):
        self.assertEqual(orders.ORDER_ID_PREFIX, 'po_')
        self.assertEqual(orders.RECEIPT_ID_PREFIX, 'rcp_')
        self.assertEqual(orders.ORDER_STATUSES, (
            'draft', 'approved', 'partially_received', 'received',
            'cancelled'))
        self.assertEqual(orders.EVENT_ACTIONS, (
            'created', 'approved', 'receipt_recorded', 'cancelled'))
        self.assertEqual(orders.DEFAULT_MAX_ORDERS_PER_TENANT, 1000)
        self.assertEqual(orders.HARD_MAX_ORDERS_PER_TENANT, 10000)
        self.assertEqual(orders.MAX_LITRES, 1_000_000_000)
        self.assertEqual(orders.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(orders.MAX_LIST_LIMIT, 500)
        self.assertIs(orders.PurchaseOrderRegistry,
                      orders.PilotPurchaseOrderStore)
        self.assertIs(orders.PurchaseOrderStore,
                      orders.PilotPurchaseOrderStore)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(orders.PurchaseOrderValidationError):
                orders.PilotPurchaseOrderStore(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(orders.PurchaseOrderValidationError):
                orders.PilotPurchaseOrderStore(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 10001):
            with self.assertRaises(orders.PurchaseOrderValidationError):
                orders.PilotPurchaseOrderStore(
                    ':memory:', max_orders_per_tenant=bad_max)

        limited = orders.PilotPurchaseOrderStore(
            ':memory:', now=FakeClock(BASE), max_orders_per_tenant=1)
        self.addCleanup(limited.close)
        self.assertEqual(limited.max_orders_per_tenant, 1)
        first = limited.create_order(
            TENANT_A, **order_payload(
                idempotency_key='existing-key'))
        self.assertEqual(first['revision'], 1)
        with self.assertRaises(orders.PurchaseOrderLimitError) as caught:
            limited.create_order(
                TENANT_A, **order_payload(
                    supplier_label='Synthetic Supplier B'))
        self.assertEqual(str(caught.exception),
                         'Purchase order limit reached for this tenant')
        self.assertEqual(len(limited.list_orders(TENANT_A)), 1)
        # Idempotent replay still succeeds at the tenant order limit.
        replay = limited.create_order(
            TENANT_A, **order_payload(
                idempotency_key='existing-key'))
        self.assertEqual(replay, first)
        self.assertEqual(len(limited.list_orders(TENANT_A)), 1)
        self.assertEqual(len(limited.list_history(TENANT_A)), 1)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-orders' / 'pilot.sqlite3'
            with orders.PilotPurchaseOrderStore(
                    path, now=FakeClock(BASE)) as disk:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                created = disk.create_order(
                    TENANT_A, **order_payload())
                self.assertRegex(created['order_id'],
                                 orders.ORDER_ID_PATTERN)
            disk.close()
            for call in (
                    lambda: disk.create_order(TENANT_A, **order_payload()),
                    lambda: disk.get_order(TENANT_A, PO_A),
                    lambda: disk.list_orders(TENANT_A),
                    lambda: disk.approve_order(TENANT_A, PO_A),
                    lambda: disk.cancel_order(TENANT_A, PO_A),
                    lambda: disk.record_receipt(TENANT_A, PO_A, 1),
                    lambda: disk.list_receipts(TENANT_A),
                    lambda: disk.list_history(TENANT_A),
                    lambda: disk.list_audit(TENANT_A)):
                with self.assertRaises(
                        orders.PurchaseOrderStorageError) as caught:
                    call()
                self.assertEqual(str(caught.exception),
                                 'Purchase order storage is closed')

        with orders.PurchaseOrderRegistry(
                ':memory:', now=lambda: BASE) as memory:
            alias_record = memory.create_order(
                TENANT_A, **order_payload())
            self.assertEqual(alias_record['status'], 'draft')
        with self.assertRaises(orders.PurchaseOrderStorageError):
            memory.list_orders(TENANT_A)

        for bad_path in (123, '', '.', None):
            with self.assertRaises(
                    orders.PurchaseOrderStorageError) as caught:
                orders.PilotPurchaseOrderStore(bad_path)
            self.assertEqual(str(caught.exception),
                             'Purchase order storage unavailable')
        with tempfile.TemporaryDirectory() as raw_tmp:
            directory_as_db = Path(raw_tmp) / 'is-a-directory'
            directory_as_db.mkdir()
            with self.assertRaises(orders.PurchaseOrderStorageError):
                orders.PilotPurchaseOrderStore(directory_as_db)
            symlink_path = Path(raw_tmp) / 'link.sqlite3'
            target = Path(raw_tmp) / 'target.sqlite3'
            target.write_text('', encoding='utf-8')
            try:
                symlink_path.symlink_to(target)
            except (OSError, NotImplementedError):
                pass
            else:
                with self.assertRaises(orders.PurchaseOrderStorageError):
                    orders.PilotPurchaseOrderStore(symlink_path)

    def test_create_validation_secret_free_errors_and_no_partial_writes(self):
        store = orders.PilotPurchaseOrderStore(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       'ten\nb', 't' * 201, 7, []):
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.create_order(tenant, **order_payload())
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.get_order(tenant, PO_A)
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_orders(tenant)
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_receipts(tenant)
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_history(tenant)
        for bad_id in (None, '', 'bad id', 'po_SHORT', 7, [],
                       'po_' + 'A' * 24, SECRET_MARKER):
            with self.assertRaises(orders.PurchaseOrderValidationError) as caught:
                store.get_order(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception),
                             'Purchase order id is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            if bad_id is not None:
                with self.assertRaises(
                        orders.PurchaseOrderValidationError) as caught:
                    store.list_receipts(TENANT_A, bad_id)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                with self.assertRaises(
                        orders.PurchaseOrderValidationError) as caught:
                    store.list_history(TENANT_A, bad_id)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertIsNone(store.get_order(TENANT_A, PO_A))
        for call in (
                lambda: store.approve_order(TENANT_A, PO_A),
                lambda: store.cancel_order(TENANT_A, PO_A),
                lambda: store.record_receipt(TENANT_A, PO_A, 1)):
            with self.assertRaises(
                    orders.PurchaseOrderNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Purchase order not found')

        for bad_label in (None, 7, [], '', '   ', 'x' * 121,
                          'line\nbreak', 'del\x7flabel',
                          'token=' + SECRET_MARKER,
                          'password: ' + SECRET_MARKER,
                          'sk-' + SECRET_MARKER):
            with self.assertRaises(orders.PurchaseOrderValidationError) as caught:
                store.create_order(
                    TENANT_A, **order_payload(supplier_label=bad_label))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(orders.PurchaseOrderValidationError) as caught:
                store.create_order(
                    TENANT_A, **order_payload(contract_label=bad_label))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        # 120-character labels are accepted at the boundary.
        boundary = store.create_order(
            TENANT_A, **order_payload(
                supplier_label='S' * 120, contract_label='C' * 120))
        self.assertEqual(len(boundary['supplier_label']), 120)
        self.assertEqual(len(boundary['contract_label']), 120)

        for bad_litres in (
                None, True, False, 0, -1, 1.5, '100', [], {},
                math.nan, math.inf, -math.inf,
                orders.MAX_LITRES + 1):
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                store.create_order(
                    TENANT_A, **order_payload(litres_ordered=bad_litres))
            self.assertEqual(
                str(caught.exception),
                'litres_ordered must be a positive integer from 1 to '
                '1000000000')
        for bad_date in (
                None, 7, [], '', '2026-12-21T00:00:00',
                datetime(2026, 12, 21, tzinfo=timezone.utc),
                '2026-02-30', '2026-1-1', '2026-12-21 ', '21-12-2026',
                'bad\n' + SECRET_MARKER):
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                store.create_order(
                    TENANT_A, **order_payload(
                        requested_delivery_date=bad_date))
            self.assertEqual(
                str(caught.exception),
                'requested_delivery_date must be a valid YYYY-MM-DD date')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_key in (
                7, [], '', 'bad key', 'x' * 129,
                'token=' + SECRET_MARKER,
                'token:' + SECRET_MARKER):
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                store.create_order(
                    TENANT_A, **order_payload(
                        idempotency_key=bad_key))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in (1, [], '', '   ', 'x' * 255, 'bad\nactor'):
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.create_order(
                    TENANT_A, **order_payload(actor=bad_actor))
        for extra_field in ('price', 'cost', 'currency', 'customer',
                            'customer_name', 'contact', 'contact_email',
                            'email', 'phone', 'api_key', 'password',
                            'secret', 'token', 'credentials'):
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                store.create_order(
                    TENANT_A, **order_payload(
                        **{extra_field: SECRET_MARKER}))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(len(store.list_orders(TENANT_A)), 1)
        self.assertEqual(len(store.list_history(TENANT_A)), 1)

        # Labels trimmed, date object accepted, max litre boundary accepted.
        date_created = store.create_order(
            TENANT_A, supplier_label='  Synthetic Supplier Trim  ',
            contract_label='  Synthetic Contract Trim  ',
            litres_ordered=orders.MAX_LITRES,
            requested_delivery_date=date(2028, 2, 29))
        self.assertEqual(date_created['supplier_label'],
                         'Synthetic Supplier Trim')
        self.assertEqual(date_created['contract_label'],
                         'Synthetic Contract Trim')
        self.assertEqual(date_created['requested_delivery_date'],
                         '2028-02-29')
        self.assertEqual(date_created['litres_ordered'],
                         orders.MAX_LITRES)


class OrderLifecycleOverdueTests(unittest.TestCase):
    def test_create_approve_cancel_lifecycle_and_overdue_injected_clock(self):
        clock = FakeClock(BASE)
        store = orders.PilotPurchaseOrderStore(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        created = store.create_order(
            TENANT_A, **order_payload(
                supplier_label='  Synthetic Supplier A  ',
                contract_label='  Synthetic Contract 2026  '),
            actor='alice')
        self.assertEqual(created, {
            'tenant_id': TENANT_A,
            'order_id': 'po_' + '0' * 24,
            'supplier_label': 'Synthetic Supplier A',
            'contract_label': 'Synthetic Contract 2026',
            'litres_ordered': 100,
            'litres_received': 0,
            'remaining_litres': 100,
            'requested_delivery_date': '2026-12-25',
            'status': 'draft',
            'is_overdue': False,
            'overdue_days': 0,
            'evaluated_at': iso(BASE),
            'revision': 1,
            'idempotency_key': None,
            'created_by': 'alice',
            'created_at': iso(BASE),
            'updated_by': 'alice',
            'updated_at': iso(BASE),
            'approved_by': None,
            'approved_at': None,
            'cancelled_by': None,
            'cancelled_at': None,
            'external_calls': 0,
        })
        self.assertEqual(store.get_order(TENANT_A, created['order_id']),
                         created)
        self.assertIsNone(store.get_order(TENANT_B, created['order_id']))
        history = store.list_history(TENANT_A)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['action'], 'created')
        self.assertEqual(history[0]['at'], iso(BASE))
        self.assertEqual(history[0]['detail'], {
            'supplier_label': 'Synthetic Supplier A',
            'contract_label': 'Synthetic Contract 2026',
            'litres_ordered': 100,
            'requested_delivery_date': '2026-12-25',
            'status': 'draft',
            'revision': 1,
            'idempotency_key': None,
        })

        # Draft orders are never overdue, even after the requested date.
        self.assertFalse(store.get_order(
            TENANT_A, created['order_id'],
            at=datetime(2026, 12, 28, tzinfo=timezone.utc))['is_overdue'])

        clock.value = BASE + HOUR
        approved = store.approve_order(
            TENANT_A, created['order_id'], actor='bob')
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(approved['revision'], 2)
        self.assertEqual(approved['approved_by'], 'bob')
        self.assertEqual(approved['approved_at'], iso(BASE + HOUR))
        self.assertEqual(approved['updated_by'], 'bob')
        self.assertEqual(approved['updated_at'], iso(BASE + HOUR))
        self.assertFalse(approved['is_overdue'])
        self.assertEqual(approved['overdue_days'], 0)
        approve_event = store.list_history(TENANT_A)[-1]
        self.assertEqual(approve_event['action'], 'approved')
        self.assertEqual(approve_event['detail'], {
            'from_status': 'draft', 'to_status': 'approved',
            'revision': 2,
        })
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.approve_order(TENANT_A, created['order_id'])
        self.assertEqual(str(caught.exception), 'Order is already approved')

        # Exact requested date (UTC) is not overdue; next days are overdue.
        clock.value = datetime(2026, 12, 25, 23, 59, 59, tzinfo=timezone.utc)
        same_day = store.get_order(TENANT_A, created['order_id'])
        self.assertFalse(same_day['is_overdue'])
        self.assertEqual(same_day['overdue_days'], 0)
        self.assertEqual(same_day['evaluated_at'], iso(clock.value))
        clock.value = datetime(2026, 12, 26, 0, 0, 0, tzinfo=timezone.utc)
        overdue_one = store.get_order(TENANT_A, created['order_id'])
        self.assertTrue(overdue_one['is_overdue'])
        self.assertEqual(overdue_one['overdue_days'], 1)
        self.assertEqual(overdue_one['status'], 'approved')
        clock.value = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        overdue_two = store.get_order(TENANT_A, created['order_id'])
        self.assertTrue(overdue_two['is_overdue'])
        self.assertEqual(overdue_two['overdue_days'], 2)
        # Explicit aware at overrides injected clock; offset normalized to UTC.
        plus8 = timezone(timedelta(hours=8))
        explicit = store.get_order(
            TENANT_A, created['order_id'],
            at=datetime(2026, 12, 26, 8, 0, 0, tzinfo=plus8))
        self.assertEqual(explicit['evaluated_at'],
                         '2026-12-26T00:00:00.000000+00:00')
        self.assertTrue(explicit['is_overdue'])
        self.assertEqual(explicit['overdue_days'], 1)

        # Approved unreceived order can be cancelled; overdue clears.
        clock.value = datetime(2026, 12, 26, 3, 0, 0, tzinfo=timezone.utc)
        cancelled = store.cancel_order(
            TENANT_A, created['order_id'], actor='carol',
            reason='Synthetic cancellation reason')
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(cancelled['revision'], 3)
        self.assertEqual(cancelled['cancelled_by'], 'carol')
        self.assertEqual(cancelled['cancelled_at'], iso(clock.value))
        self.assertEqual(cancelled['approved_by'], 'bob')
        self.assertEqual(cancelled['approved_at'], iso(BASE + HOUR))
        self.assertFalse(cancelled['is_overdue'])
        self.assertEqual(cancelled['overdue_days'], 0)
        cancel_event = store.list_history(TENANT_A)[-1]
        self.assertEqual(cancel_event['action'], 'cancelled')
        self.assertEqual(cancel_event['detail'], {
            'from_status': 'approved', 'to_status': 'cancelled',
            'reason': 'Synthetic cancellation reason', 'revision': 3,
        })
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.cancel_order(TENANT_A, created['order_id'])
        self.assertEqual(str(caught.exception), 'Order is already cancelled')
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.approve_order(TENANT_A, created['order_id'])
        self.assertEqual(str(caught.exception),
                         'Only draft orders can be approved')
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.record_receipt(TENANT_A, created['order_id'], 1)
        self.assertEqual(str(caught.exception),
                         'Cancelled order cannot receive receipts')

        # Draft cancellation, repeated cancel, and cancelled approval errors.
        clock.value = BASE + 2 * HOUR
        draft = store.create_order(TENANT_A, **order_payload(
            supplier_label='Draft Supplier'))
        cancelled_draft = store.cancel_order(
            TENANT_A, draft['order_id'], actor='dave')
        self.assertEqual(cancelled_draft['status'], 'cancelled')
        self.assertEqual(cancelled_draft['revision'], 2)
        self.assertEqual(cancelled_draft['cancelled_by'], 'dave')
        self.assertEqual([event['action'] for event in
                          store.list_history(TENANT_A, draft['order_id'])],
                         ['created', 'cancelled'])
        with self.assertRaises(orders.PurchaseOrderStateError):
            store.cancel_order(TENANT_A, draft['order_id'])
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.approve_order(TENANT_A, draft['order_id'])
        self.assertEqual(str(caught.exception),
                         'Only draft orders can be approved')
        # Missing/foreign mutations are generic not-found and non-mutating.
        for call in (
                lambda: store.approve_order(TENANT_A, PO_C),
                lambda: store.cancel_order(TENANT_A, PO_C),
                lambda: store.record_receipt(TENANT_A, PO_C, 1),
                lambda: store.approve_order(TENANT_B, created['order_id']),
                lambda: store.cancel_order(TENANT_B, created['order_id']),
                lambda: store.record_receipt(
                    TENANT_B, created['order_id'], 1)):
            with self.assertRaises(
                    orders.PurchaseOrderNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Purchase order not found')

    def test_receipts_balances_overdelivery_state_errors_and_audit(self):
        clock = FakeClock(BASE)
        store = orders.PilotPurchaseOrderStore(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        created = store.create_order(
            TENANT_A, **order_payload(), actor='alice')
        order_id = created['order_id']
        # Receipt on draft is refused without mutation/receipt/event.
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.record_receipt(TENANT_A, order_id, 10)
        self.assertEqual(str(caught.exception),
                         'Order must be approved before receipts')
        self.assertEqual(store.list_receipts(TENANT_A), [])
        self.assertEqual(len(store.list_history(TENANT_A)), 1)
        clock.value = BASE + 10 * SECOND
        approved = store.approve_order(TENANT_A, order_id, actor='bob')
        self.assertEqual(approved['revision'], 2)

        # Invalid receipt quantities are fixed validation errors.
        history_before = store.list_history(TENANT_A)
        for bad_litres in (
                None, True, False, 0, -1, 1.5, '30', [], {},
                math.nan, math.inf, orders.MAX_LITRES + 1):
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                store.record_receipt(TENANT_A, order_id, bad_litres)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(store.list_history(TENANT_A), history_before)
        self.assertEqual(store.list_receipts(TENANT_A), [])

        clock.value = BASE + 20 * SECOND
        partial = store.record_receipt(
            TENANT_A, order_id, 30, actor='carol')
        self.assertEqual(partial['status'], 'partially_received')
        self.assertEqual(partial['litres_ordered'], 100)
        self.assertEqual(partial['litres_received'], 30)
        self.assertEqual(partial['remaining_litres'], 70)
        self.assertEqual(partial['revision'], 3)
        self.assertEqual(partial['updated_by'], 'carol')
        self.assertEqual(partial['updated_at'], iso(BASE + 20 * SECOND))
        receipts = store.list_receipts(TENANT_A)
        self.assertEqual(receipts, [{
            'tenant_id': TENANT_A,
            'receipt_id': 'rcp_' + '0' * 24,
            'order_id': order_id,
            'litres_received': 30,
            'received_by': 'carol',
            'received_at': iso(BASE + 20 * SECOND),
            'idempotency_key': None,
            'order_status_after': 'partially_received',
        }])
        receipt_event = store.list_history(TENANT_A)[-1]
        self.assertEqual(receipt_event['action'], 'receipt_recorded')
        self.assertEqual(receipt_event['detail'], {
            'receipt_id': 'rcp_' + '0' * 24,
            'litres_received': 30,
            'previous_litres_received': 0,
            'total_litres_received': 30,
            'litres_ordered': 100,
            'previous_status': 'approved',
            'new_status': 'partially_received',
            'idempotency_key': None,
            'revision': 3,
        })

        # Over-delivery cannot exceed ordered litres; no partial write/event.
        clock.value = BASE + 30 * SECOND
        before_exceed = (store.get_order(TENANT_A, order_id),
                         store.list_receipts(TENANT_A),
                         store.list_history(TENANT_A))
        with self.assertRaises(
                orders.PurchaseOrderReceiptExceededError) as caught:
            store.record_receipt(TENANT_A, order_id, 71)
        self.assertEqual(str(caught.exception),
                         'Receipt would exceed ordered litres')
        self.assertEqual((store.get_order(TENANT_A, order_id),
                          store.list_receipts(TENANT_A),
                          store.list_history(TENANT_A)), before_exceed)

        clock.value = BASE + 40 * SECOND
        received = store.record_receipt(
            TENANT_A, order_id, 70, actor='dan')
        self.assertEqual(received['status'], 'received')
        self.assertEqual(received['litres_received'], 100)
        self.assertEqual(received['remaining_litres'], 0)
        self.assertEqual(received['revision'], 4)
        self.assertEqual(received['updated_by'], 'dan')
        self.assertEqual(received['updated_at'], iso(BASE + 40 * SECOND))
        receipts = store.list_receipts(TENANT_A, order_id)
        self.assertEqual([item['litres_received'] for item in receipts],
                         [30, 70])
        self.assertEqual([item['order_status_after'] for item in receipts],
                         ['partially_received', 'received'])
        final_events = store.list_history(TENANT_A, order_id)
        self.assertEqual([item['action'] for item in final_events],
                         ['created', 'approved', 'receipt_recorded',
                          'receipt_recorded'])
        self.assertEqual(final_events[-1]['detail']['previous_status'],
                         'partially_received')
        self.assertEqual(final_events[-1]['detail']['new_status'], 'received')

        # Received terminal protections and partial cancel protection.
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.record_receipt(TENANT_A, order_id, 1)
        self.assertEqual(str(caught.exception),
                         'Order is already fully received')
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.cancel_order(TENANT_A, order_id)
        self.assertEqual(str(caught.exception),
                         'Received order cannot be cancelled')
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.approve_order(TENANT_A, order_id)
        self.assertEqual(str(caught.exception),
                         'Only draft orders can be approved')

        # Partially received order cannot be cancelled; overdue stays true
        # until fully received, and clears on completion.
        clock.value = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
        overdue_order = store.create_order(
            TENANT_A, **order_payload(
                supplier_label='Overdue Supplier',
                requested_delivery_date='2026-12-20', litres_ordered=50))
        store.approve_order(TENANT_A, overdue_order['order_id'])
        clock.value = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
        partial_overdue = store.record_receipt(
            TENANT_A, overdue_order['order_id'], 20)
        self.assertEqual(partial_overdue['status'], 'partially_received')
        self.assertTrue(partial_overdue['is_overdue'])
        self.assertEqual(partial_overdue['overdue_days'], 1)
        with self.assertRaises(orders.PurchaseOrderStateError) as caught:
            store.cancel_order(TENANT_A, overdue_order['order_id'])
        self.assertEqual(str(caught.exception),
                         'Partially received order cannot be cancelled')
        completed = store.record_receipt(
            TENANT_A, overdue_order['order_id'], 30)
        self.assertEqual(completed['status'], 'received')
        self.assertFalse(completed['is_overdue'])
        self.assertEqual(completed['overdue_days'], 0)

        # Extra financial/contact fields are refused on all mutations.
        for call in (
                lambda: store.approve_order(
                    TENANT_A, overdue_order['order_id'],
                    price=SECRET_MARKER),
                lambda: store.cancel_order(
                    TENANT_A, overdue_order['order_id'],
                    customer=SECRET_MARKER),
                lambda: store.record_receipt(
                    TENANT_A, overdue_order['order_id'], 1,
                    price=SECRET_MARKER),
                lambda: store.record_receipt(
                    TENANT_A, overdue_order['order_id'], 1,
                    email=SECRET_MARKER)):
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_create_and_receipt_idempotency_per_tenant_scope(self):
        clock = FakeClock(BASE)
        store = orders.PilotPurchaseOrderStore(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        first = store.create_order(
            TENANT_A, **order_payload(
                idempotency_key='create-key-1'),
            actor='alice')
        self.assertEqual(first['idempotency_key'], 'create-key-1')
        self.assertEqual(len(store.list_orders(TENANT_A)), 1)
        self.assertEqual(len(store.list_history(TENANT_A)), 1)
        # Exact replay returns the existing record unchanged, even with a
        # different actor and no duplicate row/event.
        replay = store.create_order(
            TENANT_A, **order_payload(
                idempotency_key='create-key-1'),
            actor='different-actor')
        self.assertEqual(replay, first)
        self.assertEqual(len(store.list_orders(TENANT_A)), 1)
        self.assertEqual(len(store.list_history(TENANT_A)), 1)
        # Reusing the same key for any changed immutable create field conflicts.
        for changed in (
                {'supplier_label': 'Other Supplier'},
                {'contract_label': 'Other Contract'},
                {'litres_ordered': 101},
                {'requested_delivery_date': '2026-12-24'}):
            payload = order_payload(idempotency_key='create-key-1')
            payload.update(changed)
            with self.assertRaises(
                    orders.PurchaseOrderConflictError) as caught:
                store.create_order(TENANT_A, **payload)
            self.assertEqual(
                str(caught.exception),
                'Idempotency key already used for a different order request')
        self.assertEqual(len(store.list_orders(TENANT_A)), 1)
        self.assertEqual(len(store.list_history(TENANT_A)), 1)
        # Different key with same payload creates a distinct order.
        different_key = store.create_order(
            TENANT_A, **order_payload(idempotency_key='create-key-2'))
        self.assertNotEqual(different_key['order_id'], first['order_id'])
        self.assertEqual(len(store.list_orders(TENANT_A)), 2)

        # Tenant B may use the same create idempotency key independently.
        other_tenant = store.create_order(
            TENANT_B, **order_payload(
                supplier_label='Tenant B Supplier',
                idempotency_key='create-key-1'))
        self.assertEqual(other_tenant['tenant_id'], TENANT_B)
        self.assertEqual(other_tenant['supplier_label'], 'Tenant B Supplier')
        self.assertNotEqual(other_tenant['order_id'], first['order_id'])
        self.assertEqual(len(store.list_orders(TENANT_B)), 1)
        self.assertEqual(len(store.list_history(TENANT_B)), 1)

        # Receipt idempotency: same key/order/litres replays without duplicate.
        store.approve_order(TENANT_A, first['order_id'], actor='bob')
        clock.value = BASE + 30 * SECOND
        partial = store.record_receipt(
            TENANT_A, first['order_id'], 30, actor='carol',
            idempotency_key='receipt-key-1')
        self.assertEqual(partial['litres_received'], 30)
        self.assertEqual(partial['status'], 'partially_received')
        receipts_before = store.list_receipts(TENANT_A)
        history_before = store.list_history(TENANT_A)
        self.assertEqual(len(receipts_before), 1)
        self.assertEqual(len(history_before), 4)
        clock.value = BASE + 60 * SECOND
        replay_receipt = store.record_receipt(
            TENANT_A, first['order_id'], 30, actor='other-actor',
            idempotency_key='receipt-key-1')
        self.assertEqual(replay_receipt['order_id'], first['order_id'])
        self.assertEqual(replay_receipt['litres_received'], 30)
        self.assertEqual(replay_receipt['revision'], 3)
        self.assertEqual(replay_receipt['updated_at'],
                         iso(BASE + 30 * SECOND))
        self.assertEqual(store.list_receipts(TENANT_A), receipts_before)
        self.assertEqual(store.list_history(TENANT_A), history_before)
        # Same receipt key with different litres or a different order conflicts.
        with self.assertRaises(orders.PurchaseOrderConflictError) as caught:
            store.record_receipt(
                TENANT_A, first['order_id'], 20,
                idempotency_key='receipt-key-1')
        self.assertEqual(
            str(caught.exception),
            'Idempotency key already used for a different receipt request')
        with self.assertRaises(orders.PurchaseOrderConflictError) as caught:
            store.record_receipt(
                TENANT_A, different_key['order_id'], 30,
                idempotency_key='receipt-key-1')
        self.assertEqual(
            str(caught.exception),
            'Idempotency key already used for a different receipt request')
        self.assertEqual(store.list_receipts(TENANT_A), receipts_before)
        self.assertEqual(store.list_history(TENANT_A), history_before)

        # Completing order then replaying old receipt key is harmless/no-op.
        completed = store.record_receipt(
            TENANT_A, first['order_id'], 70, actor='dan')
        self.assertEqual(completed['status'], 'received')
        history_after_complete = store.list_history(TENANT_A)
        replay_after_received = store.record_receipt(
            TENANT_A, first['order_id'], 30, actor='other',
            idempotency_key='receipt-key-1')
        self.assertEqual(replay_after_received['status'], 'received')
        self.assertEqual(replay_after_received['litres_received'], 100)
        self.assertEqual(store.list_history(TENANT_A),
                         history_after_complete)
        self.assertEqual(len(store.list_receipts(TENANT_A)), 2)

        # Tenant B can use same receipt key on its own order; create and receipt
        # keys are separate per-operation scopes (same string allowed).
        store.approve_order(TENANT_B, other_tenant['order_id'])
        tenant_b_receipt = store.record_receipt(
            TENANT_B, other_tenant['order_id'], 10,
            idempotency_key='receipt-key-1')
        self.assertEqual(tenant_b_receipt['litres_received'], 10)
        self.assertEqual(tenant_b_receipt['status'], 'partially_received')
        shared_scope = store.create_order(
            TENANT_B, **order_payload(
                supplier_label='Tenant B Shared Scope',
                idempotency_key='shared-operation-key'))
        store.approve_order(TENANT_B, shared_scope['order_id'])
        shared_receipt = store.record_receipt(
            TENANT_B, shared_scope['order_id'], 5,
            idempotency_key='shared-operation-key')
        self.assertEqual(shared_receipt['litres_received'], 5)
        self.assertEqual(len(store.list_receipts(TENANT_B)), 2)

    def test_tenant_isolation_filters_history_redaction_and_pagination(self):
        clock = FakeClock(BASE)
        store = orders.PilotPurchaseOrderStore(
            ':memory:', now=clock,
            id_generator=DeterministicIds([
                PO_A, PO_A, PO_B, PO_C, RCP_A, RCP_A]))
        self.addCleanup(store.close)
        # Same order_id exists independently in two tenants.
        a1 = store.create_order(
            TENANT_A, **order_payload(
                supplier_label='Synthetic Supplier A',
                contract_label='Contract A', litres_ordered=100,
                requested_delivery_date='2026-12-25',
                actor='token=' + SECRET_MARKER))
        b1 = store.create_order(
            TENANT_B, **order_payload(
                supplier_label='Synthetic Supplier B',
                contract_label='Contract B', litres_ordered=200,
                requested_delivery_date='2026-12-25'))
        a2 = store.create_order(
            TENANT_A, **order_payload(
                supplier_label='Synthetic Supplier B',
                contract_label='Contract B', litres_ordered=50,
                requested_delivery_date='2026-12-20'))
        a3 = store.create_order(
            TENANT_A, **order_payload(
                supplier_label='Synthetic Supplier A',
                contract_label='Contract A', litres_ordered=25,
                requested_delivery_date='2026-12-18'))
        self.assertEqual(a1['order_id'], PO_A)
        self.assertEqual(b1['order_id'], PO_A)
        self.assertEqual(a2['order_id'], PO_B)
        self.assertEqual(a3['order_id'], PO_C)
        # Secret-like creator actor is redacted in record and history.
        self.assertEqual(a1['created_by'], orders.REDACTED)
        self.assertEqual(store.list_history(TENANT_A, PO_A)[0]['actor'],
                         orders.REDACTED)
        self.assertNotIn(SECRET_MARKER,
                         json.dumps(store.list_history(TENANT_A),
                                    sort_keys=True))
        self.assertEqual(store.get_order(TENANT_A, PO_A), a1)
        self.assertEqual(store.get_order(TENANT_B, PO_A), b1)
        self.assertIsNone(store.get_order(TENANT_B, PO_B))
        self.assertIsNone(store.get_order('tenant_gamma', PO_A))

        # Approve A order1/order2 and B order1, leave A order3 draft.
        store.approve_order(TENANT_A, PO_A)
        store.approve_order(TENANT_A, PO_B)
        store.approve_order(TENANT_B, PO_A)
        # Receipts in both tenants reuse same receipt_id independently.
        partial_a = store.record_receipt(
            TENANT_A, PO_A, 30, actor='operator-a')
        partial_b = store.record_receipt(
            TENANT_B, PO_A, 50, actor='password=' + SECRET_MARKER)
        self.assertEqual(partial_a['order_id'], PO_A)
        self.assertEqual(partial_b['order_id'], PO_A)
        self.assertEqual(partial_b['litres_received'], 50)
        self.assertEqual(partial_b['updated_by'], orders.REDACTED)
        receipts_a = store.list_receipts(TENANT_A)
        receipts_b = store.list_receipts(TENANT_B)
        self.assertEqual([item['receipt_id'] for item in receipts_a], [RCP_A])
        self.assertEqual([item['receipt_id'] for item in receipts_b], [RCP_A])
        self.assertEqual(receipts_a[0]['litres_received'], 30)
        self.assertEqual(receipts_b[0]['litres_received'], 50)
        self.assertEqual(receipts_b[0]['received_by'], orders.REDACTED)
        self.assertNotIn(SECRET_MARKER,
                         json.dumps(store.list_history(TENANT_B),
                                    sort_keys=True))
        # Mutating A same order_id never changed B's record/status.
        reloaded_b = store.get_order(TENANT_B, PO_A)
        self.assertEqual(reloaded_b['litres_ordered'], 200)
        self.assertEqual(reloaded_b['litres_received'], 50)
        self.assertEqual(reloaded_b['supplier_label'],
                         'Synthetic Supplier B')
        self.assertEqual(reloaded_b['status'], 'partially_received')
        self.assertEqual(partial_a['supplier_label'],
                         'Synthetic Supplier A')

        # Overdue at BASE UTC date 2026-12-21:
        # A1 partial due 25 -> not overdue; A2 approved due 20 -> overdue 1 day;
        # A3 draft due 18 -> never overdue; B1 partial due 25 -> not overdue.
        listed_a = store.list_orders(TENANT_A)
        self.assertEqual([item['order_id'] for item in listed_a],
                         [PO_C, PO_B, PO_A])
        self.assertFalse(listed_a[0]['is_overdue'])
        self.assertTrue(listed_a[1]['is_overdue'])
        self.assertEqual(listed_a[1]['overdue_days'], 1)
        self.assertFalse(listed_a[2]['is_overdue'])
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(TENANT_A, status='draft')],
                         [PO_C])
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(TENANT_A, status='approved')],
                         [PO_B])
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(
                              TENANT_A, status='partially_received')],
                         [PO_A])
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(
                              TENANT_A,
                              supplier_label='Synthetic Supplier A')],
                         [PO_C, PO_A])
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(
                              TENANT_A, contract_label='Contract B')],
                         [PO_B])
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(TENANT_A, overdue=True)],
                         [PO_B])
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(TENANT_A, overdue=False)],
                         [PO_C, PO_A])
        # Future explicit instant makes A1 overdue as well.
        future_at = datetime(2026, 12, 26, tzinfo=timezone.utc)
        future_list = store.list_orders(
            TENANT_A, overdue=True, at=future_at)
        self.assertEqual([item['order_id'] for item in future_list],
                         [PO_B, PO_A])
        self.assertTrue(all(item['evaluated_at'] == iso(future_at)
                            for item in future_list))
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(
                              TENANT_A, overdue=False, at=future_at)],
                         [PO_C])
        self.assertEqual([item['order_id'] for item in
                          store.list_orders(TENANT_A, limit=1, offset=1)],
                         [PO_B])
        self.assertEqual(len(store.list_orders(TENANT_B)), 1)
        self.assertEqual(store.list_orders(TENANT_B)[0]['order_id'], PO_A)

        for bad_status in ('open', '', 'DRAFT', 7, None):
            if bad_status is None:
                continue
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_orders(TENANT_A, status=bad_status)
        for bad_overdue in (1, 0, 'true', [], {}):
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_orders(TENANT_A, overdue=bad_overdue)
        for bad_label in ('', '   ', 'token=' + SECRET_MARKER):
            with self.assertRaises(orders.PurchaseOrderValidationError) as caught:
                store.list_orders(TENANT_A, supplier_label=bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(orders.PurchaseOrderValidationError) as caught:
                store.list_orders(TENANT_A, contract_label=bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_limit in (0, 501, True, 1.5, '2'):
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_orders(TENANT_A, limit=bad_limit)
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_receipts(TENANT_A, limit=bad_limit)
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_history(TENANT_A, limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_orders(TENANT_A, offset=bad_offset)
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_receipts(TENANT_A, offset=bad_offset)
            with self.assertRaises(orders.PurchaseOrderValidationError):
                store.list_history(TENANT_A, offset=bad_offset)
        for bad_action in ('deleted', '', 'CREATED', 7, SECRET_MARKER):
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                store.list_history(TENANT_A, action=bad_action)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        history_a = store.list_history(TENANT_A)
        self.assertEqual(len(history_a), 6)
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in history_a))
        self.assertEqual(store.list_audit(TENANT_A), history_a)
        self.assertEqual([item['action'] for item in
                          store.list_history(TENANT_A, PO_A)],
                         ['created', 'approved', 'receipt_recorded'])
        self.assertEqual(len(store.list_history(
            TENANT_A, action='receipt_recorded')), 1)
        self.assertEqual(store.list_history(
            TENANT_A, limit=1, offset=1)[0]['event_id'],
            history_a[1]['event_id'])
        self.assertEqual([item['action'] for item in
                          store.list_history(TENANT_B)],
                         ['created', 'approved', 'receipt_recorded'])
        self.assertEqual(store.list_history(TENANT_A, PO_B, action='approved'),
                         [item for item in history_a
                          if item['order_id'] == PO_B
                          and item['action'] == 'approved'])
        self.assertEqual(store.list_history('tenant_gamma'), [])
        self.assertEqual(store.list_receipts('tenant_gamma'), [])
        self.assertEqual(store.list_audit('tenant_gamma'), [])

        # Foreign/missing id mutations are generic not-found and non-mutating.
        b_before = store.get_order(TENANT_B, PO_A)
        with self.assertRaises(orders.PurchaseOrderNotFoundError):
            store.approve_order(TENANT_B, PO_B)
        with self.assertRaises(orders.PurchaseOrderNotFoundError):
            store.cancel_order(TENANT_B, PO_B)
        with self.assertRaises(orders.PurchaseOrderNotFoundError):
            store.record_receipt(TENANT_B, PO_B, 1)
        self.assertEqual(store.get_order(TENANT_B, PO_A), b_before)

        # JSON-safe records/history/receipts contain no marker or extra PII.
        blob = json.dumps({
            'orders_a': store.list_orders(TENANT_A),
            'orders_b': store.list_orders(TENANT_B),
            'receipts_a': store.list_receipts(TENANT_A),
            'receipts_b': store.list_receipts(TENANT_B),
            'history_a': history_a,
            'history_b': store.list_history(TENANT_B),
        }, sort_keys=True, allow_nan=False)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertNotIn('@example.', blob)


class PersistenceConcurrencyHygieneTests(unittest.TestCase):
    def test_persistence_reopen_schema_raw_bytes_closed_and_triggers(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-order-policy' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = orders.PilotPurchaseOrderStore(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            created = store.create_order(
                TENANT_A, **order_payload(), actor='ops')
            clock.value = BASE + 10 * SECOND
            approved = store.approve_order(
                TENANT_A, created['order_id'],
                actor='token=' + SECRET_MARKER)
            self.assertEqual(approved['approved_by'], orders.REDACTED)
            clock.value = BASE + 20 * SECOND
            partial = store.record_receipt(
                TENANT_A, created['order_id'], 30,
                actor='password=' + SECRET_MARKER)
            self.assertEqual(partial['status'], 'partially_received')
            self.assertEqual(partial['litres_received'], 30)
            self.assertEqual(partial['revision'], 3)
            history_before = store.list_history(TENANT_A)
            receipts_before = store.list_receipts(TENANT_A)
            self.assertEqual(len(history_before), 3)
            self.assertEqual(len(receipts_before), 1)
            self.assertEqual(receipts_before[0]['received_by'],
                             orders.REDACTED)
            self.assertEqual([item['actor'] for item in history_before],
                             ['ops', orders.REDACTED, orders.REDACTED])
            self.assertNotIn(SECRET_MARKER,
                             json.dumps(history_before, sort_keys=True))

            # Rejected secret/price/contact inputs leave no marker in DB bytes.
            with self.assertRaises(orders.PurchaseOrderSecretError) as caught:
                store.create_order(
                    TENANT_A, **order_payload(
                        supplier_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                store.create_order(
                    TENANT_A, **order_payload(price=SECRET_MARKER))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A), history_before)

            columns = set()
            for table in (orders.ORDERS_TABLE, orders.RECEIPTS_TABLE,
                          orders.EVENTS_TABLE):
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
                'tenant_id', 'order_id', 'supplier_label', 'contract_label',
                'litres_ordered', 'litres_received',
                'requested_delivery_date', 'status', 'idempotency_key',
                'revision', 'created_by', 'created_at', 'updated_by',
                'updated_at', 'approved_by', 'approved_at', 'cancelled_by',
                'cancelled_at', 'receipt_id', 'received_by', 'received_at',
                'order_status_after', 'event_id', 'action', 'actor', 'at',
                'detail',
            })
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

            store.close()
            store.close()
            reopened = orders.PilotPurchaseOrderStore(
                path, now=lambda: BASE + 30 * SECOND)
            self.addCleanup(reopened.close)
            persisted = reopened.get_order(TENANT_A, created['order_id'])
            self.assertEqual(
                {key: value for key, value in persisted.items()
                 if key != 'evaluated_at'},
                {key: value for key, value in partial.items()
                 if key != 'evaluated_at'})
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_before)
            self.assertEqual(reopened.list_receipts(TENANT_A),
                             receipts_before)
            completed = reopened.record_receipt(
                TENANT_A, created['order_id'], 70, actor='ops')
            self.assertEqual(completed['status'], 'received')
            self.assertEqual(completed['revision'], 4)
            self.assertEqual(completed['remaining_litres'], 0)
            history_after = reopened.list_history(TENANT_A)
            self.assertEqual(len(history_after), 4)
            self.assertEqual([item['action'] for item in history_after],
                             ['created', 'approved', 'receipt_recorded',
                              'receipt_recorded'])
            self.assertEqual(len(reopened.list_receipts(TENANT_A)), 2)

            # Cross-table and append-only/immutable/lifecycle triggers persist.
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_purchase_orders'
                    ' WHERE tenant_id=? AND order_id=?',
                    (TENANT_A, created['order_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_purchase_orders SET supplier_label=?'
                    ' WHERE tenant_id=? AND order_id=?',
                    ('Tampered', TENANT_A, created['order_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_purchase_orders SET litres_ordered=99,'
                    ' revision=5 WHERE tenant_id=? AND order_id=?',
                    (TENANT_A, created['order_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_purchase_orders SET litres_received=0,'
                    ' status=?, revision=5'
                    ' WHERE tenant_id=? AND order_id=?',
                    ('approved', TENANT_A, created['order_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_purchase_order_receipts'
                    ' SET litres_received=99 WHERE tenant_id=?',
                    (TENANT_A,))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_purchase_order_receipts'
                    ' WHERE tenant_id=?', (TENANT_A,))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_purchase_order_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_purchase_order_events'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A), history_after)
            self.assertEqual(reopened.get_order(
                TENANT_A, created['order_id']), completed)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

    def test_concurrent_order_limit_idempotency_and_receipt_serialization(self):
        store = orders.PilotPurchaseOrderStore(
            ':memory:', now=FakeClock(BASE), max_orders_per_tenant=3)
        self.addCleanup(store.close)
        existing = store.create_order(
            TENANT_A, **order_payload(
                supplier_label='Existing Supplier',
                idempotency_key='existing-key'))
        # Fill remaining two slots concurrently; five fail with limit error.
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(
                store.create_order, TENANT_A, **order_payload(
                    supplier_label=f'Supplier {index}'))
                for index in range(7)]
            successes = 0
            limit_errors = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except orders.PurchaseOrderLimitError:
                    limit_errors += 1
        self.assertEqual((successes, limit_errors), (2, 5))
        self.assertEqual(len(store.list_orders(TENANT_A)), 3)
        self.assertEqual(len(store.list_history(TENANT_A)), 3)
        replay_at_limit = store.create_order(
            TENANT_A, **order_payload(
                supplier_label='Existing Supplier',
                idempotency_key='existing-key'))
        self.assertEqual(replay_at_limit['order_id'], existing['order_id'])
        self.assertEqual(len(store.list_orders(TENANT_A)), 3)
        self.assertEqual(len(store.list_history(TENANT_A)), 3)

        # Concurrent same-key/same-payload creates in tenant B all replay one
        # order (no duplicates/events); different payload conflicts.
        with ThreadPoolExecutor(max_workers=8) as pool:
            race_results = list(pool.map(
                lambda index: store.create_order(
                    TENANT_B, **order_payload(
                        supplier_label='Race Fuel Supplier',
                        idempotency_key='race-create-key'),
                    actor=f'worker-{index}'),
                range(12)))
        self.assertEqual(len(race_results), 12)
        self.assertEqual(len({item['order_id'] for item in race_results}), 1)
        self.assertEqual(len(store.list_orders(TENANT_B)), 1)
        self.assertEqual(len(store.list_history(TENANT_B)), 1)
        race_order = race_results[0]
        with self.assertRaises(orders.PurchaseOrderConflictError) as caught:
            store.create_order(
                TENANT_B, **order_payload(
                    supplier_label='Other Race Supplier',
                    idempotency_key='race-create-key'))
        self.assertEqual(
            str(caught.exception),
            'Idempotency key already used for a different order request')
        self.assertEqual(len(store.list_orders(TENANT_B)), 1)

        # Concurrent distinct receipts serialize: exactly ten 10L receipts
        # succeed to reach ordered 100 litres; the remaining two hit terminal
        # received state.
        store.approve_order(TENANT_B, race_order['order_id'])
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(
                store.record_receipt, TENANT_B, race_order['order_id'], 10,
                actor=f'receiver-{index}') for index in range(12)]
            receipt_successes = 0
            state_errors = 0
            for future in futures:
                try:
                    future.result()
                    receipt_successes += 1
                except orders.PurchaseOrderStateError as error:
                    self.assertIn(
                        str(error),
                        ('Order is already fully received',
                         'Partially received order cannot be cancelled'))
                    state_errors += 1
        self.assertEqual((receipt_successes, state_errors), (10, 2))
        final = store.get_order(TENANT_B, race_order['order_id'])
        self.assertEqual(final['status'], 'received')
        self.assertEqual(final['litres_received'], 100)
        self.assertEqual(final['remaining_litres'], 0)
        self.assertEqual(final['revision'], 12)
        self.assertEqual(len(store.list_receipts(TENANT_B)), 10)
        history_b = store.list_history(TENANT_B)
        self.assertEqual(len(history_b), 1 + 1 + 10)
        self.assertEqual(
            [item['action'] for item in history_b].count('receipt_recorded'),
            10)
        self.assertEqual(len(store.list_orders(TENANT_A)), 3)

    def test_clock_formats_explicit_at_import_schema_and_commercial_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = orders.PilotPurchaseOrderStore(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_order = aware.create_order(
            TENANT_A, **order_payload())
        self.assertEqual(aware_order['created_at'], iso(BASE))
        self.assertEqual(aware_order['evaluated_at'], iso(BASE))
        epoch = orders.PilotPurchaseOrderStore(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_order(
            TENANT_A, **order_payload())['updated_at'], iso(BASE))
        iso_clock = orders.PilotPurchaseOrderStore(
            ':memory:', now=lambda: '2026-12-21T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_order(
            TENANT_A, **order_payload())['updated_at'], iso(BASE))
        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 21),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = orders.PilotPurchaseOrderStore(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                bad_store.create_order(TENANT_A, **order_payload())
            self.assertEqual(str(caught.exception),
                             'Purchase order clock is invalid')
            self.assertEqual(
                bad_store.list_orders(TENANT_A, at=BASE), [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = orders.PilotPurchaseOrderStore(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(
                orders.PurchaseOrderValidationError) as caught:
            raising.create_order(TENANT_A, **order_payload())
        self.assertEqual(str(caught.exception),
                         'Purchase order clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Explicit aware at overrides a bad clock for create/approve/read;
        # malformed/naive explicit at fails cleanly without mutation.
        override = orders.PilotPurchaseOrderStore(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(override.close)
        first = override.create_order(
            TENANT_A, **order_payload(
                supplier_label='First Supplier'))
        override._now = FakeClock('bad clock value')
        second = override.create_order(
            TENANT_A, **order_payload(
                supplier_label='Second Supplier'),
            at=(BASE + 5 * SECOND).astimezone(plus8))
        self.assertEqual(second['created_at'], iso(BASE + 5 * SECOND))
        approved = override.approve_order(
            TENANT_A, first['order_id'],
            at=(BASE + 10 * SECOND).astimezone(plus8))
        self.assertEqual(approved['approved_at'], iso(BASE + 10 * SECOND))
        read = override.get_order(
            TENANT_A, first['order_id'],
            at=datetime(2026, 12, 26, 8, 0, 0, tzinfo=plus8))
        self.assertEqual(read['evaluated_at'],
                         '2026-12-26T00:00:00.000000+00:00')
        self.assertTrue(read['is_overdue'])
        with self.assertRaises(
                orders.PurchaseOrderValidationError) as caught:
            override.get_order(TENANT_A, first['order_id'])
        self.assertEqual(str(caught.exception),
                         'Purchase order clock is invalid')
        history_before = override.list_history(TENANT_A)
        for bad_at in ('bad', datetime(2026, 12, 21), True, [],
                       SECRET_MARKER, '2026-12-21T00:00:00'):
            with self.assertRaises(
                    orders.PurchaseOrderValidationError) as caught:
                override.approve_order(
                    TENANT_A, second['order_id'], at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(override.list_history(TENANT_A), history_before)

        source = Path(orders.__file__).read_text(encoding='utf-8')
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
            'tenant_auth',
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

        # Public results/history/receipts are strict JSON safe and contain no
        # prices, costs, customers, currencies or buyer/contact markers.
        store = orders.PilotPurchaseOrderStore(
            ':memory:', now=lambda: BASE)
        self.addCleanup(store.close)
        record = store.create_order(TENANT_A, **order_payload(
            supplier_label='Synthetic Fuel Supplier',
            contract_label='Synthetic Contract'))
        store.approve_order(TENANT_A, record['order_id'])
        store.record_receipt(TENANT_A, record['order_id'], 10)
        payloads = store.list_orders(TENANT_A)
        payloads.append(store.get_order(TENANT_A, record['order_id']))
        receipt_rows = store.list_receipts(TENANT_A)
        history_rows = store.list_history(TENANT_A)
        result = {
            'orders': payloads,
            'receipts': receipt_rows,
            'history': history_rows,
        }
        blob = json.dumps(result, sort_keys=True, allow_nan=False).lower()
        for marker in ('price', 'pricing', 'currency', 'invoice', 'payment',
                       'revenue', '$', 'usd', 'customer', 'buyer', 'cost',
                       'commitment'):
            self.assertNotIn(marker, blob)
        self.assertNotIn(SECRET_MARKER, blob)
        self.assertEqual(set(orders.ORDER_STATUSES), {
            'draft', 'approved', 'partially_received', 'received',
            'cancelled'})
        self.assertEqual(record['external_calls'], 0)
        self.assertEqual(
            store.get_order(TENANT_A, record['order_id'])['external_calls'], 0)
        self.assertEqual(receipt_rows[0]['order_status_after'],
                         'partially_received')


if __name__ == '__main__':
    unittest.main()
