"""A386 deterministic synthetic tests for pilot weighbridge ticket registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real weighbridge,
scale, device, authority, customer, contact, price, cost, currency, network,
email, provider, deployment, secret or package calls. Covers caller-supplied
tenant tickets (ticket/site/vehicle labels, bounded gross/tare/net masses with
strict net=gross-tare validation, optional expected-net/tolerance discrepancy
flags), recorded/verified/disputed/voided lifecycle, history queries, strict
tenant isolation, list filters/pagination/status summary, append-only audit
triggers, private persistence/reopen, concurrency/id collision, clock formats,
secret-free non-echoing errors, and caller-supplied/live-scale honesty hygiene.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_weighbridge_tickets as tickets

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
SECRET_MARKER = 'SYNTHETIC-A386-SECRET-MARKER-91'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
WBT_A = 'wbt_' + 'a' * 24
WBT_B = 'wbt_' + 'b' * 24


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


def ticket_payload(**overrides):
    value = {
        'ticket_label': 'Synthetic Ticket A',
        'site_label': 'SITE-01',
        'vehicle_label': 'VEH-01',
        'gross_mass_kg': '42000.5',
        'tare_mass_kg': '12000.25',
        'net_mass_kg': '30000.25',
    }
    value.update(overrides)
    return value


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_context_aliases_bounds(self):
        self.assertEqual(tickets.TICKETS_TABLE, 'pilot_weighbridge_tickets')
        self.assertEqual(tickets.EVENTS_TABLE,
                         'pilot_weighbridge_ticket_events')
        self.assertEqual(tickets.TICKET_ID_PREFIX, 'wbt_')
        self.assertEqual(tickets.TICKET_ID_PATTERN, r'^wbt_[0-9a-f]{24}$')
        self.assertEqual(tickets.STATUSES,
                         ('recorded', 'verified', 'disputed', 'voided'))
        self.assertEqual(tickets.EVENT_ACTIONS,
                         ('created', 'status_changed'))
        self.assertEqual(tickets.LEGAL_TRANSITIONS, {
            'recorded': ('verified', 'disputed', 'voided'),
            'disputed': ('verified', 'voided'),
            'verified': (),
            'voided': (),
        })
        self.assertEqual(tickets.TICKET_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(tickets.MAX_MASS_KG, Decimal('1000000000'))
        self.assertEqual(tickets.MAX_DECIMAL_PLACES, 6)
        self.assertEqual(tickets.DEFAULT_MAX_TICKETS_PER_TENANT, 5000)
        self.assertEqual(tickets.HARD_MAX_TICKETS_PER_TENANT, 20000)
        self.assertEqual(tickets.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(tickets.MAX_LIST_LIMIT, 500)
        self.assertEqual(tickets.MAX_LIST_OFFSET, 100000)
        self.assertIs(tickets.WeighbridgeTicketRegistry,
                      tickets.PilotWeighbridgeTicketRegistry)
        self.assertIs(tickets.PilotWeighbridgeTicketStore,
                      tickets.PilotWeighbridgeTicketRegistry)
        self.assertIs(tickets.WeighbridgeTicketStore,
                      tickets.PilotWeighbridgeTicketRegistry)
        self.assertIs(tickets.WeighbridgeError,
                      tickets.WeighbridgeTicketError)
        self.assertEqual(
            tickets.WeighbridgeTicketValidationError.status, 422)
        self.assertEqual(
            tickets.WeighbridgeTicketStorageError.status, 503)
        self.assertEqual(
            tickets.WeighbridgeTicketConflictError.code,
            'weighbridge_ticket_conflict')

        for bad_now in (42, 'clock', []):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError):
                tickets.PilotWeighbridgeTicketRegistry(
                    ':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError):
                tickets.PilotWeighbridgeTicketRegistry(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 20001):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                tickets.PilotWeighbridgeTicketRegistry(
                    ':memory:', max_tickets_per_tenant=bad_max)
            self.assertIn('max_tickets_per_tenant', str(caught.exception))

        limited = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE), max_tickets_per_tenant=1,
            id_generator=DeterministicIds())
        self.addCleanup(limited.close)
        first = limited.create_ticket(TENANT_A, **ticket_payload())
        self.assertEqual(first['ticket_id'], 'wbt_' + '0' * 24)
        with self.assertRaises(
                tickets.WeighbridgeTicketLimitError) as caught:
            limited.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Ticket Limit B'))
        self.assertEqual(
            str(caught.exception),
            'Weighbridge ticket limit reached for this tenant')
        other = limited.create_ticket(
            TENANT_B, **ticket_payload(
                ticket_label='Synthetic Ticket Limit C'))
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_history(TENANT_A)), 1)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        tickets.WeighbridgeTicketStorageError) as caught:
                    tickets.PilotWeighbridgeTicketRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Weighbridge ticket registry storage unavailable')

        with tickets.PilotWeighbridgeTicketRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds()) as store:
            created = store.create_ticket(TENANT_A, **ticket_payload())
            self.assertEqual(created['ticket_id'], 'wbt_' + '0' * 24)
            self.assertEqual(store.get_ticket(
                TENANT_A, created['ticket_id']), created)
        store.close()
        store.close()
        with self.assertRaises(
                tickets.WeighbridgeTicketStorageError) as caught:
            store.list_tickets(TENANT_A)
        self.assertEqual(
            str(caught.exception),
            'Weighbridge ticket registry storage unavailable')

        bad_output = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        self.addCleanup(bad_output.close)
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            bad_output.create_ticket(TENANT_A, **ticket_payload())
        self.assertEqual(
            str(caught.exception),
            'Weighbridge ticket id generator is invalid')
        self.assertEqual(bad_output.list_tickets(TENANT_A)['items'], [])
        self.assertEqual(bad_output.list_history(TENANT_A), [])

        def raising_generator(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        raising = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=raising_generator)
        self.addCleanup(raising.close)
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            raising.create_ticket(TENANT_A, **ticket_payload())
        self.assertEqual(
            str(caught.exception),
            'Weighbridge ticket id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_tickets(TENANT_A)['items'], [])


class CreateValidationDiscrepancyTests(unittest.TestCase):
    def test_create_validation_mass_balance_ids_secret_free_and_extra_fields(
            self):
        store = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)
        first = store.create_ticket(TENANT_A, **ticket_payload())
        self.assertEqual(first['ticket_id'], 'wbt_' + '0' * 24)
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['ticket_label'], 'Synthetic Ticket A')
        self.assertEqual(first['site_label'], 'SITE-01')
        self.assertEqual(first['vehicle_label'], 'VEH-01')
        self.assertEqual(first['gross_mass_kg'], '42000.5')
        self.assertEqual(first['tare_mass_kg'], '12000.25')
        self.assertEqual(first['net_mass_kg'], '30000.25')
        self.assertIsNone(first['expected_net_mass_kg'])
        self.assertEqual(first['tolerance_kg'], '0')
        self.assertIsNone(first['variance_kg'])
        self.assertIsNone(first['absolute_variance_kg'])
        self.assertIs(first['within_tolerance'], True)
        self.assertIs(first['discrepancy_flag'], False)
        self.assertIs(first['discrepancy_assessed'], False)
        self.assertEqual(first['status'], 'recorded')
        self.assertIs(first['is_recorded'], True)
        self.assertIs(first['is_verified'], False)
        self.assertIs(first['is_disputed'], False)
        self.assertIs(first['is_voided'], False)
        self.assertEqual(first['created_at'], iso(BASE))
        self.assertEqual(first['updated_at'], iso(BASE))
        self.assertEqual(first['status_changed_at'], iso(BASE))
        self.assertEqual(first['created_by'], 'system')
        self.assertEqual(first['updated_by'], 'system')
        self.assertEqual(first['revision'], 1)
        self.assertIsNone(first['verified_at'])
        self.assertIsNone(first['disputed_at'])
        self.assertIsNone(first['voided_at'])
        self.assertEqual(first['record_source'], tickets.TICKET_SOURCE)
        self.assertIs(first['live_scale_integration'], False)
        self.assertEqual(first['external_calls'], 0)

        canonical = store.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Canonical Masses',
                site_label='SITE-02', vehicle_label='VEH-02',
                gross_mass_kg=Decimal('100.5000000'),
                tare_mass_kg=20,
                net_mass_kg=80.5,
                expected_net_mass_kg=Decimal('80.50'),
                tolerance_kg='0.000',
                actor='  ops  '))
        self.assertEqual(canonical['gross_mass_kg'], '100.5')
        self.assertEqual(canonical['tare_mass_kg'], '20')
        self.assertEqual(canonical['net_mass_kg'], '80.5')
        self.assertEqual(canonical['expected_net_mass_kg'], '80.5')
        self.assertEqual(canonical['tolerance_kg'], '0')
        self.assertEqual(canonical['variance_kg'], '0')
        self.assertEqual(canonical['absolute_variance_kg'], '0')
        self.assertIs(canonical['within_tolerance'], True)
        self.assertIs(canonical['discrepancy_flag'], False)
        self.assertIs(canonical['discrepancy_assessed'], True)
        self.assertEqual(canonical['created_by'], 'ops')

        entries_before = store.list_tickets(TENANT_A, limit=500)['items']
        history_before = store.list_history(TENANT_A, limit=500)

        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 'x\n', 't' * 201, ['tenant']):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    bad_tenant, **ticket_payload(
                        ticket_label='Synthetic Bad Tenant'))
            self.assertEqual(
                str(caught.exception), 'A valid tenant_id is required')

        for bad_label in (None, 123, '', '   ', 'bad\nlabel',
                          'bad\x00label', '\ud800', 'x' * 161):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(ticket_label=bad_label))
            message = str(caught.exception)
            self.assertTrue(message.startswith('ticket_label'), message)
            self.assertNotIn(SECRET_MARKER, message)
        for secret_label in (
                'token=' + SECRET_MARKER, 'Bearer SYNTHETICTOKEN',
                'sk-' + 'a' * 12, 'password: ' + SECRET_MARKER):
            with self.assertRaises(
                    tickets.WeighbridgeTicketSecretError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(ticket_label=secret_label))
            self.assertEqual(
                str(caught.exception),
                'ticket_label must not contain secret-like values')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for field in ('site_label', 'vehicle_label'):
            for bad_opaque in (None, 123, '', ' SITE', 'SITE 1', 'SITE/1',
                               'SITE@1', 'x' * 65, '\ud800'):
                with self.assertRaises(
                        tickets.WeighbridgeTicketValidationError) as caught:
                    store.create_ticket(
                        TENANT_A, **ticket_payload(
                            ticket_label='Synthetic Bad Opaque',
                            **{field: bad_opaque}))
                self.assertEqual(
                    str(caught.exception), field + ' is invalid')
            for secret_opaque in ('sk-' + 'a' * 12,
                                  'AKIA' + 'ABCDEFGH'):
                with self.assertRaises(
                        tickets.WeighbridgeTicketSecretError) as caught:
                    store.create_ticket(
                        TENANT_A, **ticket_payload(
                            ticket_label='Synthetic Secret Opaque',
                            **{field: secret_opaque}))
                self.assertEqual(
                    str(caught.exception),
                    field + ' must not contain secret-like values')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Inline Secret Opaque',
                        **{field: 'token=' + SECRET_MARKER}))
            self.assertEqual(
                str(caught.exception), field + ' is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for field in ('gross_mass_kg', 'tare_mass_kg', 'net_mass_kg'):
            for bad_mass in (None, True, False, [], {}, ' 10', '10 ',
                             '1e3', 'abc', '-1', math.nan, math.inf,
                             -math.inf, Decimal('NaN'), 10 ** 12,
                             '1000000000.000001', '1.1234567'):
                overrides = ticket_payload(
                    ticket_label='Synthetic Bad Mass')
                overrides[field] = bad_mass
                with self.assertRaises(
                        tickets.WeighbridgeTicketValidationError) as caught:
                    store.create_ticket(TENANT_A, **overrides)
                message = str(caught.exception)
                self.assertTrue(message.startswith(field), message)
                self.assertNotIn(SECRET_MARKER, message)
            for negative in (-1, Decimal('-0.5'), -1.5):
                overrides = ticket_payload(
                    ticket_label='Synthetic Negative Mass')
                overrides[field] = negative
                with self.assertRaises(
                        tickets.WeighbridgeTicketValidationError) as caught:
                    store.create_ticket(TENANT_A, **overrides)
                self.assertEqual(
                    str(caught.exception),
                    field + ' must be a zero-or-more bounded decimal')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Zero Gross',
                    gross_mass_kg=0, tare_mass_kg=0, net_mass_kg=0))
        self.assertEqual(
            str(caught.exception),
            'gross_mass_kg must be greater than zero')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Zero Net',
                    gross_mass_kg=100, tare_mass_kg=100, net_mass_kg=0))
        self.assertEqual(
            str(caught.exception),
            'net_mass_kg must be greater than zero')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Gross Below Tare',
                    gross_mass_kg=10, tare_mass_kg=20, net_mass_kg=1))
        self.assertEqual(
            str(caught.exception),
            'gross_mass_kg must be greater than or equal to tare_mass_kg')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Mass Mismatch',
                    gross_mass_kg=100, tare_mass_kg=20, net_mass_kg=81))
        self.assertEqual(
            str(caught.exception),
            'net_mass_kg must equal gross_mass_kg minus tare_mass_kg')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Mass Mismatch Fraction',
                    gross_mass_kg='100.1', tare_mass_kg='20.05',
                    net_mass_kg='80.06'))
        self.assertEqual(
            str(caught.exception),
            'net_mass_kg must equal gross_mass_kg minus tare_mass_kg')

        for bad_expected in (-1, Decimal('-0.1'), '1000000000.000001',
                             '1.1234567', ' 100', math.nan, True, []):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Bad Expected',
                        expected_net_mass_kg=bad_expected))
            self.assertIn('expected_net_mass_kg', str(caught.exception))
        for bad_tolerance in (-1, Decimal('-0.1'), '-5',
                              '1000000000.000001', '1.1234567', ' 1',
                              math.inf, True, []):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Bad Tolerance',
                        tolerance_kg=bad_tolerance))
            self.assertIn('tolerance_kg', str(caught.exception))

        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Bad Actor', actor=bad_actor))
            self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = store.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Redacted Actor',
                actor='token=' + SECRET_MARKER))
        self.assertEqual(redacted['created_by'], tickets.REDACTED)
        self.assertEqual(store.list_history(TENANT_A, limit=500)[-1]['actor'],
                         tickets.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_history(TENANT_A, limit=500), sort_keys=True))

        for bad_id in ('', 'wbt_', 'wbt_123', 'WBT_' + 'a' * 24,
                       'cgn_' + 'a' * 24, 'wbt_' + 'G' * 24,
                       'wbt_' + 'a' * 25, 123, [], '\ud800'):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Bad Ticket Id'),
                    ticket_id=bad_id)
            self.assertEqual(str(caught.exception), 'ticket_id is invalid')

        for extra in (
                {'price': 10}, {'cost': 10}, {'currency': 'AUD'},
                {'customer': SECRET_MARKER}, {'contact': 'Synthetic'},
                {'email': 'synthetic@example.invalid'}, {'phone': '000'},
                {'authority': SECRET_MARKER}, {'scale_id': 'SCALE-1'},
                {'token': SECRET_MARKER}, {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Extra Field', **extra))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        entries_before = store.list_tickets(TENANT_A, limit=500)['items']
        history_before = store.list_history(TENANT_A, limit=500)
        with self.assertRaises(
                tickets.WeighbridgeTicketConflictError) as caught:
            store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='  SYNTHETIC   TICKET A  '))
        self.assertEqual(
            str(caught.exception), 'Weighbridge ticket already exists')
        self.assertEqual(
            store.list_tickets(TENANT_A, limit=500)['items'], entries_before)
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)

        explicit = store.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Explicit Id'), ticket_id=WBT_A)
        self.assertEqual(explicit['ticket_id'], WBT_A)
        with self.assertRaises(
                tickets.WeighbridgeTicketConflictError) as caught:
            store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Explicit Id Duplicate'),
                ticket_id=WBT_A)
        self.assertEqual(
            str(caught.exception), 'Weighbridge ticket already exists')
        tenant_b = store.create_ticket(
            TENANT_B, **ticket_payload(
                ticket_label='Synthetic Ticket A'), ticket_id=WBT_A)
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['ticket_id'], WBT_A)
        self.assertEqual(store.list_tickets(TENANT_B)['items'], [tenant_b])
        self.assertEqual(store.get_ticket(TENANT_A, WBT_A), explicit)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))

    def test_discrepancy_flags_tolerance_boundaries_and_pure_helper(self):
        store = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)
        within = store.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Within Tolerance',
                gross_mass_kg=120, tare_mass_kg='15.5',
                net_mass_kg='104.5', expected_net_mass_kg=100,
                tolerance_kg=5))
        self.assertIs(within['discrepancy_assessed'], True)
        self.assertEqual(within['expected_net_mass_kg'], '100')
        self.assertEqual(within['tolerance_kg'], '5')
        self.assertEqual(within['variance_kg'], '4.5')
        self.assertEqual(within['absolute_variance_kg'], '4.5')
        self.assertIs(within['within_tolerance'], True)
        self.assertIs(within['discrepancy_flag'], False)
        boundary = store.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Boundary Tolerance',
                gross_mass_kg=120, tare_mass_kg=15,
                net_mass_kg=105, expected_net_mass_kg=100,
                tolerance_kg=5))
        self.assertEqual(boundary['variance_kg'], '5')
        self.assertEqual(boundary['absolute_variance_kg'], '5')
        self.assertIs(boundary['within_tolerance'], True)
        self.assertIs(boundary['discrepancy_flag'], False)
        over = store.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Over Tolerance',
                gross_mass_kg=121, tare_mass_kg='15.999999',
                net_mass_kg='105.000001', expected_net_mass_kg=100,
                tolerance_kg=5))
        self.assertEqual(over['variance_kg'], '5.000001')
        self.assertEqual(over['absolute_variance_kg'], '5.000001')
        self.assertIs(over['within_tolerance'], False)
        self.assertIs(over['discrepancy_flag'], True)
        negative = store.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Negative Variance',
                gross_mass_kg=100, tare_mass_kg=10,
                net_mass_kg=90, expected_net_mass_kg=100,
                tolerance_kg=5))
        self.assertEqual(negative['variance_kg'], '-10')
        self.assertEqual(negative['absolute_variance_kg'], '10')
        self.assertIs(negative['within_tolerance'], False)
        self.assertIs(negative['discrepancy_flag'], True)
        unassessed = store.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Not Assessed',
                gross_mass_kg=100, tare_mass_kg=10,
                net_mass_kg=90, tolerance_kg=5))
        self.assertIsNone(unassessed['expected_net_mass_kg'])
        self.assertIsNone(unassessed['variance_kg'])
        self.assertIsNone(unassessed['absolute_variance_kg'])
        self.assertIs(unassessed['within_tolerance'], True)
        self.assertIs(unassessed['discrepancy_flag'], False)
        self.assertIs(unassessed['discrepancy_assessed'], False)

        pure = tickets.compute_weighbridge_discrepancy(
            '104.5', expected_net_mass_kg=100, tolerance_kg=5)
        self.assertEqual(pure['net_mass_kg'], '104.5')
        self.assertEqual(pure['variance_kg'], '4.5')
        self.assertEqual(pure['absolute_variance_kg'], '4.5')
        self.assertIs(pure['within_tolerance'], True)
        self.assertIs(pure['discrepancy_flag'], False)
        self.assertIs(pure['discrepancy_assessed'], True)
        pure_over = tickets.compute_weighbridge_discrepancy(
            100, expected_net_mass_kg=100.5, tolerance_kg=0.25)
        self.assertEqual(pure_over['variance_kg'], '-0.5')
        self.assertEqual(pure_over['absolute_variance_kg'], '0.5')
        self.assertIs(pure_over['discrepancy_flag'], True)
        pure_none = tickets.compute_weighbridge_discrepancy(100)
        self.assertIsNone(pure_none['variance_kg'])
        self.assertIs(pure_none['discrepancy_assessed'], False)
        for bad_net, message in (
                (0, 'net_mass_kg must be greater than zero'),
                (-1, 'net_mass_kg must be a zero-or-more bounded decimal'),
                ('abc', 'net_mass_kg must be a plain bounded decimal string')):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                tickets.compute_weighbridge_discrepancy(bad_net)
            self.assertEqual(str(caught.exception), message)
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            tickets.compute_weighbridge_discrepancy(100, tolerance_kg=-1)
        self.assertEqual(
            str(caught.exception),
            'tolerance_kg must be a zero-or-more bounded decimal')


class LifecycleIsolationListingTests(unittest.TestCase):
    def test_status_lifecycle_legal_transitions_history_and_redaction(self):
        clock = FakeClock(BASE)
        store = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        one = store.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Lifecycle One'))
        two = store.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Lifecycle Two', site_label='SITE-02',
            vehicle_label='VEH-02', gross_mass_kg=120, tare_mass_kg=20,
            net_mass_kg=100, expected_net_mass_kg=101, tolerance_kg=0))
        three = store.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Lifecycle Three', site_label='SITE-03'))
        four = store.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Lifecycle Four', site_label='SITE-04'))
        five = store.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Lifecycle Five', site_label='SITE-05'))

        clock.value = BASE + 5 * SECOND
        verified = store.verify_ticket(
            TENANT_A, one['ticket_id'],
            actor='token=' + SECRET_MARKER)
        self.assertEqual(verified['status'], 'verified')
        self.assertIs(verified['is_verified'], True)
        self.assertIs(verified['is_recorded'], False)
        self.assertEqual(verified['revision'], 2)
        self.assertEqual(verified['verified_at'], iso(BASE + 5 * SECOND))
        self.assertEqual(verified['status_changed_at'],
                         iso(BASE + 5 * SECOND))
        self.assertEqual(verified['updated_at'], iso(BASE + 5 * SECOND))
        self.assertEqual(verified['updated_by'], tickets.REDACTED)
        self.assertEqual(verified['created_at'], iso(BASE))
        self.assertEqual(verified['created_by'], 'system')
        history = store.list_history(
            TENANT_A, one['ticket_id'], limit=500)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed'])
        self.assertEqual(history[1]['at'], iso(BASE + 5 * SECOND))
        self.assertEqual(history[1]['actor'], tickets.REDACTED)
        self.assertEqual(history[1]['detail'], {
            'from_status': 'recorded',
            'to_status': 'verified',
            'revision': 2,
        })
        self.assertNotIn(SECRET_MARKER, json.dumps(history, sort_keys=True))
        history_before = store.list_history(TENANT_A, limit=500)
        for target in ('verified', 'disputed', 'voided'):
            with self.assertRaises(
                    tickets.WeighbridgeTicketStateError) as caught:
                store.update_status(TENANT_A, one['ticket_id'], target)
            self.assertEqual(
                str(caught.exception),
                'Invalid weighbridge ticket status transition from '
                f'verified to {target}')
        self.assertEqual(store.get_ticket(TENANT_A, one['ticket_id']),
                         verified)
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)

        clock.value = BASE + 10 * SECOND
        disputed = store.dispute_ticket(TENANT_A, two['ticket_id'])
        self.assertEqual(disputed['status'], 'disputed')
        self.assertIs(disputed['is_disputed'], True)
        self.assertEqual(disputed['disputed_at'], iso(BASE + 10 * SECOND))
        self.assertIsNone(disputed['verified_at'])
        self.assertIsNone(disputed['voided_at'])
        self.assertEqual(disputed['revision'], 2)
        self.assertIs(disputed['discrepancy_flag'], True)
        with self.assertRaises(
                tickets.WeighbridgeTicketStateError) as caught:
            store.dispute_ticket(TENANT_A, two['ticket_id'])
        self.assertEqual(
            str(caught.exception),
            'Invalid weighbridge ticket status transition from '
            'disputed to disputed')
        clock.value = BASE + 15 * SECOND
        re_verified = store.verify_ticket(
            TENANT_A, two['ticket_id'],
            at=(BASE + 20 * SECOND).astimezone(
                timezone(timedelta(hours=8))))
        self.assertEqual(re_verified['status'], 'verified')
        self.assertEqual(re_verified['revision'], 3)
        self.assertEqual(re_verified['verified_at'], iso(BASE + 20 * SECOND))
        self.assertEqual(re_verified['disputed_at'], iso(BASE + 10 * SECOND))
        self.assertIsNone(re_verified['voided_at'])
        self.assertIs(re_verified['discrepancy_flag'], True)
        self.assertEqual(re_verified['variance_kg'], '-1')

        clock.value = BASE + 25 * SECOND
        voided = store.void_ticket(TENANT_A, three['ticket_id'])
        self.assertEqual(voided['status'], 'voided')
        self.assertIs(voided['is_voided'], True)
        self.assertEqual(voided['voided_at'], iso(BASE + 25 * SECOND))
        self.assertEqual(voided['revision'], 2)
        for target in ('verified', 'disputed', 'voided'):
            with self.assertRaises(
                    tickets.WeighbridgeTicketStateError) as caught:
                store.update_status(TENANT_A, three['ticket_id'], target)
            self.assertEqual(
                str(caught.exception),
                'Invalid weighbridge ticket status transition from '
                f'voided to {target}')

        clock.value = BASE + 30 * SECOND
        disputed_four = store.dispute_ticket(TENANT_A, four['ticket_id'])
        self.assertEqual(disputed_four['status'], 'disputed')
        clock.value = BASE + 35 * SECOND
        voided_four = store.void_ticket(TENANT_A, four['ticket_id'])
        self.assertEqual(voided_four['status'], 'voided')
        self.assertEqual(voided_four['revision'], 3)
        self.assertEqual(voided_four['disputed_at'], iso(BASE + 30 * SECOND))
        self.assertEqual(voided_four['voided_at'], iso(BASE + 35 * SECOND))
        right_five = store.void_ticket(TENANT_A, five['ticket_id'])
        self.assertEqual(right_five['status'], 'voided')
        self.assertEqual(right_five['revision'], 2)

        events_two = store.list_history(TENANT_A, two['ticket_id'], limit=500)
        self.assertEqual([row['action'] for row in events_two],
                         ['created', 'status_changed', 'status_changed'])
        self.assertEqual(events_two[1]['detail']['from_status'], 'recorded')
        self.assertEqual(events_two[1]['detail']['to_status'], 'disputed')
        self.assertEqual(events_two[2]['detail']['from_status'], 'disputed')
        self.assertEqual(events_two[2]['detail']['to_status'], 'verified')
        events_four = store.list_history(TENANT_A, four['ticket_id'])
        self.assertEqual(
            [row['detail']['to_status'] for row in events_four
             if row['action'] == 'status_changed'],
            ['disputed', 'voided'])
        self.assertEqual(events_four[1]['detail']['revision'], 2)
        self.assertEqual(events_four[2]['detail']['revision'], 3)

        # Validation/missing/foreign errors do not mutate anything.
        history_before = store.list_history(TENANT_A, limit=500)
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.update_status(TENANT_A, five['ticket_id'], 'archived')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: recorded, verified, disputed, voided')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.update_status(TENANT_A, five['ticket_id'], 'verified',
                                actor='bad\x00actor')
        self.assertEqual(str(caught.exception), 'actor is invalid')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.update_status(
                TENANT_A, five['ticket_id'], 'verified',
                at=datetime(2026, 12, 22))
        self.assertEqual(
            str(caught.exception),
            'at must be a timezone-aware timestamp')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.update_status(TENANT_A, 'bad', 'verified')
        self.assertEqual(str(caught.exception), 'ticket_id is invalid')
        with self.assertRaises(
                tickets.WeighbridgeTicketNotFoundError) as caught:
            store.update_status(TENANT_A, 'wbt_' + 'f' * 24, 'verified')
        self.assertEqual(str(caught.exception), 'Weighbridge ticket not found')
        with self.assertRaises(
                tickets.WeighbridgeTicketNotFoundError) as caught:
            store.verify_ticket(TENANT_B, five['ticket_id'])
        self.assertEqual(str(caught.exception), 'Weighbridge ticket not found')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.update_status('bad tenant', five['ticket_id'], 'verified')
        self.assertEqual(
            str(caught.exception), 'A valid tenant_id is required')
        self.assertEqual(store.list_history(TENANT_A, limit=500),
                         history_before)

    def test_list_filters_pagination_summary_isolation_and_history_queries(
            self):
        clock = FakeClock(BASE)
        store = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        ids = []
        specs = (
            ('Synthetic List A1', 'SITE-01', 'VEH-01', '120', '20', '100',
             '100', '0', TENANT_A),
            ('Synthetic List A2', 'SITE-01', 'VEH-02', '240', '40', '200',
             '190', '5', TENANT_A),
            ('Synthetic List A3', 'SITE-02', 'VEH-01', '360', '60', '300',
             '300', '0', TENANT_A),
            ('Synthetic List A4', 'SITE-02', 'VEH-02', '500', '100', '400',
             None, '5', TENANT_A),
            ('Synthetic List A5', 'SITE-01', 'VEH-01', '600', '100', '500',
             '499.5', '0.5', TENANT_A),
        )
        created = []
        for index, (label, site, vehicle, gross, tare, net, expected,
                    tolerance, tenant) in enumerate(specs):
            clock.value = BASE + index * SECOND
            fields = ticket_payload(
                ticket_label=label, site_label=site, vehicle_label=vehicle,
                gross_mass_kg=gross, tare_mass_kg=tare, net_mass_kg=net,
                expected_net_mass_kg=expected, tolerance_kg=tolerance)
            item = store.create_ticket(tenant, **fields)
            ids.append(item['ticket_id'])
            created.append(item)
        clock.value = BASE + 5 * SECOND
        tenant_b = store.create_ticket(
            TENANT_B, **ticket_payload(
                ticket_label='Synthetic List A1', site_label='SITE-09',
                vehicle_label='VEH-09', gross_mass_kg=100, tare_mass_kg=10,
                net_mass_kg=90), ticket_id=WBT_A)
        clock.value = BASE + 10 * SECOND
        verified_a3 = store.verify_ticket(TENANT_A, ids[2], actor='ops')
        clock.value = BASE + 11 * SECOND
        disputed_a4 = store.dispute_ticket(TENANT_A, ids[3], actor='ops')
        self.assertEqual(verified_a3['status'], 'verified')
        self.assertEqual(disputed_a4['status'], 'disputed')

        listed = store.list_tickets(TENANT_A, limit=500)
        self.assertEqual(listed['count'], 5)
        self.assertEqual(
            [item['ticket_id'] for item in listed['items']],
            [ids[4], ids[3], ids[2], ids[1], ids[0]])
        self.assertEqual(
            [item['created_at'] for item in listed['items']],
            [iso(BASE + index * SECOND) for index in (4, 3, 2, 1, 0)])
        self.assertEqual([item['ticket_id'] for item in store.list_tickets(
            TENANT_B)['items']], [WBT_A])
        self.assertEqual(store.list_tickets(TENANT_B)['items'][0]['tenant_id'],
                         TENANT_B)
        self.assertEqual(store.get_ticket(TENANT_A, ids[0]), created[0])
        self.assertIsNone(store.get_ticket(TENANT_A, WBT_A))
        self.assertEqual(store.get_ticket(TENANT_B, WBT_A), tenant_b)
        self.assertIsNone(store.get_ticket(TENANT_C, ids[0]))
        self.assertEqual(store.list_tickets(TENANT_C)['items'], [])

        def listed_ids(**kwargs):
            return [item['ticket_id']
                    for item in store.list_tickets(TENANT_A, **kwargs)['items']]

        self.assertEqual(listed_ids(status='verified'), [ids[2]])
        self.assertEqual(listed_ids(status='disputed'), [ids[3]])
        self.assertEqual(listed_ids(status='recorded'),
                         [ids[4], ids[1], ids[0]])
        self.assertEqual(listed_ids(status='voided'), [])
        self.assertEqual(listed_ids(discrepancy=True), [ids[1]])
        self.assertEqual(listed_ids(discrepancy=False),
                         [ids[4], ids[3], ids[2], ids[0]])
        self.assertEqual(listed_ids(site_label='SITE-01'),
                         [ids[4], ids[1], ids[0]])
        self.assertEqual(listed_ids(vehicle_label='VEH-01'),
                         [ids[4], ids[2], ids[0]])
        self.assertEqual(listed_ids(site_label='SITE-01', status='recorded'),
                         [ids[4], ids[1], ids[0]])
        self.assertEqual(listed_ids(site_label='SITE-02', status='recorded'),
                         [])
        self.assertEqual(listed_ids(site_label='SITE-02', status='disputed'),
                         [ids[3]])
        self.assertEqual(listed_ids(status='recorded', discrepancy=True),
                         [ids[1]])
        self.assertEqual(listed_ids(status='disputed', discrepancy=False),
                         [ids[3]])
        full = [ids[4], ids[3], ids[2], ids[1], ids[0]]
        for offset in range(len(full) + 2):
            page = store.list_tickets(TENANT_A, limit=1, offset=offset)
            self.assertEqual(page['count'], len(page['items']))
            self.assertEqual([item['ticket_id'] for item in page['items']],
                             full[offset:offset + 1])
        page_two = store.list_tickets(TENANT_A, limit=2, offset=1)
        self.assertEqual([item['ticket_id'] for item in page_two['items']],
                         [ids[3], ids[2]])
        self.assertEqual(store.list_tickets(
            TENANT_A, limit=500, offset=100000), {'items': [], 'count': 0})

        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.list_tickets(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.list_tickets(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.list_tickets(TENANT_A, status='Recorded')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: recorded, verified, disputed, voided')
        for bad_discrepancy in ('yes', 1, 0, [], None):
            if bad_discrepancy is None:
                continue
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.list_tickets(TENANT_A, discrepancy=bad_discrepancy)
            self.assertEqual(str(caught.exception),
                             'discrepancy must be a boolean')
        for field, value in (('site_label', 'bad site'),
                             ('vehicle_label', 'bad/vehicle')):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.list_tickets(TENANT_A, **{field: value})
            self.assertEqual(str(caught.exception), field + ' is invalid')
            with self.assertRaises(
                    tickets.WeighbridgeTicketSecretError) as caught:
                store.list_tickets(
                    TENANT_A, **{field: 'sk-' + 'a' * 12})
            self.assertEqual(
                str(caught.exception),
                field + ' must not contain secret-like values')

        summary = store.status_summary(TENANT_A)
        self.assertEqual(summary, {
            'tenant_id': TENANT_A,
            'total': 5,
            'recorded': 3,
            'verified': 1,
            'disputed': 1,
            'voided': 0,
            'discrepancies': 1,
            'not_assessed': 1,
        })
        self.assertEqual(store.status_summary(TENANT_B), {
            'tenant_id': TENANT_B,
            'total': 1,
            'recorded': 1,
            'verified': 0,
            'disputed': 0,
            'voided': 0,
            'discrepancies': 0,
            'not_assessed': 1,
        })
        self.assertEqual(store.status_summary(TENANT_C)['total'], 0)

        for bad_id in ('', 'wbt_', 'wbt_123', 'WBT_' + 'a' * 24,
                       'cgn_' + 'a' * 24, 'wbt_' + 'G' * 24,
                       'wbt_' + 'a' * 25, 123, None, []):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.get_ticket(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception), 'ticket_id is invalid')
        for bad_tenant in (None, '', 'bad tenant'):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.list_tickets(bad_tenant)
            self.assertEqual(
                str(caught.exception), 'A valid tenant_id is required')

        history_a = store.list_history(TENANT_A, limit=500)
        self.assertEqual(len(history_a), 7)
        self.assertEqual([row['event_id'] for row in history_a],
                         sorted(row['event_id'] for row in history_a))
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in history_a))
        self.assertEqual(
            [row['action'] for row in history_a[:5]],
            ['created'] * 5)
        self.assertEqual(
            [row['action'] for row in history_a[5:]],
            ['status_changed', 'status_changed'])
        self.assertEqual([row['ticket_id'] for row in history_a[:5]], ids)
        self.assertEqual(history_a[0]['detail']['ticket_label'],
                         'Synthetic List A1')
        self.assertEqual(history_a[0]['detail']['net_mass_kg'], '100')
        self.assertEqual(history_a[0]['detail']['discrepancy_flag'], False)
        self.assertEqual(history_a[1]['detail']['variance_kg'], '10')
        self.assertEqual(history_a[1]['detail']['discrepancy_flag'], True)
        self.assertEqual(history_a[2]['detail']['net_mass_kg'], '300')
        self.assertEqual(history_a[5]['detail'], {
            'from_status': 'recorded',
            'to_status': 'verified',
            'revision': 2,
        })
        self.assertEqual(history_a[6]['detail']['to_status'], 'disputed')
        self.assertEqual(history_a[6]['actor'], 'ops')
        history_b = store.list_history(TENANT_B, limit=500)
        self.assertEqual(len(history_b), 1)
        self.assertEqual(history_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(history_b[0]['ticket_id'], WBT_A)
        self.assertEqual(store.list_history(TENANT_C), [])
        self.assertNotIn(SECRET_MARKER, json.dumps(
            history_a + history_b, sort_keys=True))

        self.assertEqual(
            [row['event_id'] for row in store.list_history(
                TENANT_A, ids[2])],
            [row['event_id'] for row in history_a
             if row['ticket_id'] == ids[2]])
        self.assertEqual(
            len(store.list_history(TENANT_A, action='created')), 5)
        self.assertEqual(
            [row['ticket_id'] for row in store.list_history(
                TENANT_A, action='status_changed')],
            [ids[2], ids[3]])
        self.assertEqual(
            [row['action'] for row in store.list_history(
                TENANT_A, ids[3], action='created')],
            ['created'])
        self.assertEqual(
            [row['action'] for row in store.list_history(
                TENANT_A, ids[3], action='status_changed')],
            ['status_changed'])
        for offset in range(len(history_a) + 2):
            page = store.list_history(TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, history_a[offset:offset + 2])
        self.assertEqual(store.list_history(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_audit(TENANT_A, limit=500), history_a)
        self.assertEqual(store.list_events(TENANT_A, limit=500), history_a)
        self.assertEqual(store.ticket_history(TENANT_A, limit=500), history_a)
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.list_history(TENANT_A, action='deleted')
        self.assertEqual(
            str(caught.exception),
            'action must be one of: created, status_changed')
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            store.list_history(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'ticket_id is invalid')
        for bad_limit in (0, 501, True, '2'):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.list_history(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0'):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.list_history(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        self.assertEqual(store.list_history(TENANT_A, limit=500), history_a)
        self.assertEqual(store.list_tickets(TENANT_A, limit=500)['count'], 5)


class PersistenceConcurrencyHygieneTests(unittest.TestCase):
    def test_persistence_reopen_schema_raw_bytes_closed_and_triggers(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-weighbridge' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = tickets.PilotWeighbridgeTicketRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            first = store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Persisted One',
                    actor='token=' + SECRET_MARKER))
            self.assertEqual(first['created_by'], tickets.REDACTED)
            second = store.create_ticket(
                TENANT_A, **ticket_payload(
                    ticket_label='Synthetic Persisted Two',
                    site_label='SITE-02', vehicle_label='VEH-02',
                    gross_mass_kg=120, tare_mass_kg=20, net_mass_kg=100,
                    expected_net_mass_kg=102.5, tolerance_kg=2,
                    actor='ops'))
            clock.value = BASE + 5 * SECOND
            verified = store.verify_ticket(
                TENANT_A, second['ticket_id'], actor='ops')
            self.assertIs(verified['discrepancy_flag'], True)
            history_before = store.list_history(TENANT_A, limit=500)
            self.assertEqual(len(history_before), 3)
            self.assertEqual(
                [row['actor'] for row in history_before],
                [tickets.REDACTED, 'ops', 'ops'])
            self.assertNotIn(SECRET_MARKER, json.dumps(
                history_before, sort_keys=True))

            with self.assertRaises(
                    tickets.WeighbridgeTicketSecretError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Rejected Price',
                        price=SECRET_MARKER))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                store.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Rejected Balance',
                        gross_mass_kg=100, tare_mass_kg=20,
                        net_mass_kg=81))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A, limit=500),
                             history_before)

            columns = set()
            for table in (tickets.TICKETS_TABLE, tickets.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'price', 'cost', 'currency', 'customer', 'contact',
                    'email', 'phone', 'address', 'secret', 'credential',
                    'password', 'token', 'cookie', 'authorization',
                    'api_key', 'authority', 'jurisdiction', 'feed',
                    'source_url', 'scale_id', 'device_id', 'notes',
                    'invoice', 'payment'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'ticket_id', 'ticket_label', 'ticket_label_key',
                'site_label', 'vehicle_label', 'gross_mass_kg',
                'tare_mass_kg', 'net_mass_kg', 'expected_net_mass_kg',
                'tolerance_kg', 'status', 'created_at', 'created_by',
                'updated_at', 'updated_by', 'status_changed_at',
                'verified_at', 'disputed_at', 'voided_at', 'revision',
                'event_id', 'action', 'actor', 'at', 'detail',
            })
            self.assertEqual(len(columns), 26)
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

            store.close()
            store.close()
            reopened = tickets.PilotWeighbridgeTicketRegistry(
                path, now=lambda: BASE + 20 * SECOND)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_ticket(
                TENANT_A, first['ticket_id']), first)
            self.assertEqual(reopened.get_ticket(
                TENANT_A, second['ticket_id']), verified)
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_before)
            self.assertEqual(reopened.status_summary(TENANT_A), {
                'tenant_id': TENANT_A,
                'total': 2,
                'recorded': 1,
                'verified': 1,
                'disputed': 0,
                'voided': 0,
                'discrepancies': 1,
                'not_assessed': 1,
            })
            voided_first = reopened.void_ticket(
                TENANT_A, first['ticket_id'], actor='ops')
            self.assertEqual(voided_first['status'], 'voided')
            self.assertEqual(voided_first['voided_at'],
                             iso(BASE + 20 * SECOND))
            self.assertEqual(voided_first['revision'], 2)
            history_after = reopened.list_history(TENANT_A, limit=500)
            self.assertEqual(len(history_after), 4)
            self.assertEqual(history_after[3]['detail']['to_status'], 'voided')

            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_weighbridge_tickets'
                    ' WHERE tenant_id=? AND ticket_id=?',
                    (TENANT_A, first['ticket_id']))
            reopened._db.rollback()
            for column, value in (
                    ('ticket_label', 'Tampered'),
                    ('ticket_label_key', 'tampered'),
                    ('site_label', 'SITE-99'),
                    ('vehicle_label', 'VEH-99'),
                    ('gross_mass_kg', '1'),
                    ('tare_mass_kg', '0'),
                    ('net_mass_kg', '1'),
                    ('expected_net_mass_kg', '1'),
                    ('tolerance_kg', '9'),
                    ('created_at',
                     iso(BASE + timedelta(days=1))),
                    ('created_by', 'mallory')):
                with self.assertRaises(sqlite3.Error):
                    reopened._db.execute(
                        'UPDATE pilot_weighbridge_tickets SET '
                        f'{column}=?, revision=revision+1'
                        ' WHERE tenant_id=? AND ticket_id=?',
                        (value, TENANT_A, first['ticket_id']))
                reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_weighbridge_tickets SET revision=1'
                    ' WHERE tenant_id=? AND ticket_id=?',
                    (TENANT_A, first['ticket_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_weighbridge_tickets SET status='recorded',"
                    ' revision=revision+1'
                    ' WHERE tenant_id=? AND ticket_id=?',
                    (TENANT_A, first['ticket_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_weighbridge_ticket_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_weighbridge_ticket_events'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_after)
            self.assertEqual(reopened.get_ticket(
                TENANT_A, first['ticket_id']), voided_first)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

        closed = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        entry = closed.create_ticket(TENANT_A, **ticket_payload())
        closed.close()
        closed.close()
        calls = (
            lambda: closed.create_ticket(TENANT_A, **ticket_payload()),
            lambda: closed.get_ticket(TENANT_A, entry['ticket_id']),
            lambda: closed.update_status(
                TENANT_A, entry['ticket_id'], 'verified'),
            lambda: closed.verify_ticket(TENANT_A, entry['ticket_id']),
            lambda: closed.dispute_ticket(TENANT_A, entry['ticket_id']),
            lambda: closed.void_ticket(TENANT_A, entry['ticket_id']),
            lambda: closed.list_tickets(TENANT_A),
            lambda: closed.status_summary(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.list_audit(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(
                    tickets.WeighbridgeTicketStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Weighbridge ticket registry storage unavailable')

    def test_concurrent_limit_duplicates_id_retry_and_generator(self):
        limited = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE), max_tickets_per_tenant=5)
        self.addCleanup(limited.close)

        def attempt_unique(index):
            try:
                return limited.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label=f'Synthetic Limited {index}',
                        vehicle_label=f'VEH-{index:02d}',
                        gross_mass_kg=100 + index,
                        tare_mass_kg=20,
                        net_mass_kg=80 + index))
            except tickets.WeighbridgeTicketLimitError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(attempt_unique, range(12)))
        succeeded = [item for item in results if isinstance(item, dict)]
        limited_errors = [item for item in results
                          if isinstance(item,
                                        tickets.WeighbridgeTicketLimitError)]
        self.assertEqual(len(succeeded), 5)
        self.assertEqual(len(limited_errors), 7)
        self.assertTrue(all(
            str(item) == 'Weighbridge ticket limit reached for this tenant'
            for item in limited_errors))
        self.assertEqual(len(limited.list_tickets(
            TENANT_A, limit=500)['items']), 5)
        self.assertEqual(len(limited.list_history(
            TENANT_A, action='created', limit=500)), 5)
        other = limited.create_ticket(TENANT_B, **ticket_payload())
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_tickets(
            TENANT_A, limit=500)['items']), 5)

        raced = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE), max_tickets_per_tenant=50)
        self.addCleanup(raced.close)

        def attempt_duplicate(index):
            try:
                return raced.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label=('Synthetic Race Ticket',
                                      '  SYNTHETIC   RACE TICKET  ')[index % 2]))
            except tickets.WeighbridgeTicketConflictError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            race_results = list(pool.map(attempt_duplicate, range(8)))
        winners = [item for item in race_results
                   if isinstance(item, dict)]
        conflicts = [item for item in race_results
                     if isinstance(item,
                                   tickets.WeighbridgeTicketConflictError)]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(conflicts), 7)
        self.assertTrue(all(
            str(item) == 'Weighbridge ticket already exists'
            for item in conflicts))
        self.assertEqual(len(raced.list_tickets(TENANT_A)['items']), 1)
        self.assertEqual(len(raced.list_history(TENANT_A)), 1)
        self.assertEqual(raced.list_history(TENANT_A)[0]['action'], 'created')

        colliding_values = iter([
            'wbt_' + '0' * 23 + '1',
            'wbt_' + '0' * 23 + '1',
            'wbt_' + '0' * 23 + '2',
        ])

        def colliding_generator(prefix):
            self.assertEqual(prefix, 'wbt_')
            return next(colliding_values)

        retry = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=colliding_generator)
        self.addCleanup(retry.close)
        retry_first = retry.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Retry One'))
        retry_second = retry.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Retry Two'))
        self.assertEqual(retry_first['ticket_id'], 'wbt_' + '0' * 23 + '1')
        self.assertEqual(retry_second['ticket_id'], 'wbt_' + '0' * 23 + '2')
        self.assertEqual(len(retry.list_history(TENANT_A)), 2)

        constant_id = 'wbt_' + 'a' * 24
        exhausted = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: constant_id)
        self.addCleanup(exhausted.close)
        exhausted.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Exhausted One'))
        with self.assertRaises(
                tickets.WeighbridgeTicketStorageError) as caught:
            exhausted.create_ticket(TENANT_A, **ticket_payload(
                ticket_label='Synthetic Exhausted Two'))
        self.assertEqual(
            str(caught.exception), 'Could not allocate weighbridge ticket id')
        self.assertEqual(len(exhausted.list_tickets(TENANT_A)['items']), 1)
        self.assertEqual(len(exhausted.list_history(TENANT_A)), 1)

    def test_clock_formats_explicit_at_import_schema_and_honesty_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_ticket = aware.create_ticket(TENANT_A, **ticket_payload())
        self.assertEqual(aware_ticket['created_at'], iso(BASE))
        self.assertEqual(aware.list_history(TENANT_A)[0]['at'], iso(BASE))
        epoch = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_ticket(
            TENANT_A, **ticket_payload())['created_at'], iso(BASE))
        iso_clock = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=lambda: '2026-12-22T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_ticket(
            TENANT_A, **ticket_payload())['created_at'], iso(BASE))

        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 22),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = tickets.PilotWeighbridgeTicketRegistry(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                bad_store.create_ticket(TENANT_A, **ticket_payload())
            self.assertEqual(
                str(caught.exception),
                'Weighbridge ticket registry clock is invalid')
            self.assertEqual(bad_store.list_tickets(TENANT_A)['items'], [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])
            self.assertEqual(bad_store.status_summary(TENANT_A)['total'], 0)
        override = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(override.close)
        override.create_ticket(TENANT_A, **ticket_payload(
            ticket_label='Synthetic Clock One'))
        override._now = FakeClock('bad clock value')
        moment = BASE + 5 * SECOND
        second = override.create_ticket(
            TENANT_A, **ticket_payload(
                ticket_label='Synthetic Clock Two'),
            at=moment.astimezone(plus8))
        self.assertEqual(second['created_at'], iso(moment))
        self.assertEqual(second['updated_at'], iso(moment))
        self.assertEqual(second['status_changed_at'], iso(moment))
        self.assertEqual(override.list_history(TENANT_A)[-1]['at'],
                         iso(moment))
        self.assertEqual(len(override.list_tickets(TENANT_A)['items']), 2)
        history_before = override.list_history(TENANT_A, limit=500)
        for bad_at in ('bad', datetime(2026, 12, 22), True, [], SECRET_MARKER,
                       '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                override.create_ticket(
                    TENANT_A, **ticket_payload(
                        ticket_label='Synthetic Bad Explicit At'),
                    at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    tickets.WeighbridgeTicketValidationError) as caught:
                override.verify_ticket(
                    TENANT_A, second['ticket_id'], at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(override.list_history(TENANT_A, limit=500),
                         history_before)
        verified = override.verify_ticket(
            TENANT_A, second['ticket_id'],
            at=(moment + SECOND).astimezone(plus8))
        self.assertEqual(verified['verified_at'], iso(moment + SECOND))
        self.assertEqual(verified['status_changed_at'],
                         iso(moment + SECOND))

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = tickets.PilotWeighbridgeTicketRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(
                tickets.WeighbridgeTicketValidationError) as caught:
            raising.create_ticket(TENANT_A, **ticket_payload())
        self.assertEqual(
            str(caught.exception),
            'Weighbridge ticket registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_history(TENANT_A), [])

        source = Path(tickets.__file__).read_text(encoding='utf-8')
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
            '__future__', 'datetime', 'decimal', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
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

        self.assertIn('NOT YET READY FOR PILOTS', tickets.__doc__)
        self.assertIn('caller-supplied', tickets.__doc__.lower())
        self.assertIn('live scale', tickets.__doc__.lower())
        self.assertIn("'live_scale_integration': False", source)
        self.assertIn("'external_calls': 0", source)
        self.assertEqual(tickets.TICKET_SOURCE,
                         'caller_supplied_synthetic')
        public_results = [
            aware_ticket,
            verified,
            override.status_summary(TENANT_A),
        ]
        for payload in public_results[:2]:
            self.assertEqual(payload['record_source'],
                             tickets.TICKET_SOURCE)
            self.assertIs(payload['live_scale_integration'], False)
            self.assertEqual(payload['external_calls'], 0)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [aware_ticket, verified, override.list_history(TENANT_A, limit=500)],
            sort_keys=True))


if __name__ == '__main__':
    unittest.main()
