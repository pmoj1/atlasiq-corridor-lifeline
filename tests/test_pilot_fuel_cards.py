"""A370 focused synthetic tests: pilot tenant fuel-card registry backend.

Disposable SQLite, injected clocks, deterministic ids, synthetic card/driver/
vehicle labels only and no real card numbers/PANs, card-network calls, fuel
movement, network, email, deployment or external calls. Covers tenant-scoped
label-only fuel-card records (card label, assigned driver/vehicle labels,
active/blocked/cancelled lifecycle, caller-supplied monthly litre cap),
caller-supplied usage postings, deterministic cap-utilisation reports, strict
tenant isolation, append-only audit history and secret-free errors for
``corridor_lifeline/pilot_fuel_cards.py``.
"""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_fuel_cards as pfc

UTC = timezone.utc
TENANT_A = 'ten_a370'
TENANT_B = 'ten_b370'
ACTOR = 'synthetic-a370-operator@example.invalid'
ACTOR_B = 'synthetic-a370-supervisor@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A370-SECRET-MARKER-2f9a'
SECRET_TEXT = f'password={SECRET_MARKER}'
CARD = 'Synthetic Card A1'
DRIVER = 'Synthetic Driver A'
VEHICLE = 'Synthetic Vehicle A'
CAP = 1000


class PilotFuelCardRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'fuel-cards.sqlite3'
        self.counter = [0]

        def next_id(prefix):
            self.counter[0] += 1
            return prefix + format(self.counter[0], '024x')

        self.clock = [datetime(2026, 8, 15, 9, 0, tzinfo=UTC)]
        self.store = pfc.PilotFuelCardRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id)
        self.addCleanup(self.store.close)

    def create(self, tenant=TENANT_A, *, card_label=CARD, driver=DRIVER,
               vehicle=VEHICLE, cap=CAP, actor=ACTOR, at=None):
        return self.store.create_card(
            tenant, card_label, assigned_driver_label=driver,
            assigned_vehicle_label=vehicle, monthly_cap_litres=cap,
            actor=actor, at=at)

    def posting(self, card_id, *, litres=100, actor=ACTOR, posted_at=None,
                at=None, tenant=TENANT_A):
        return self.store.add_usage_posting(
            tenant, card_id, litres=litres, actor=actor,
            posted_at=posted_at, at=at)

    @staticmethod
    def snapshot(record):
        return {key: value for key, value in record.items()
                if key != 'audit_events'}

    def test_create_label_only_pan_rejection_and_validation(self):
        created = self.create(
            card_label='  Synthetic Card A1  ',
            driver='  Synthetic Driver A  ', vehicle='  Synthetic Vehicle A  ',
            actor='  synthetic-a370-operator@example.invalid  ')
        self.assertEqual(created['card_id'], 'fcd_' + '0' * 23 + '1')
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['card_label'], 'Synthetic Card A1')
        self.assertEqual(created['assigned_driver_label'], 'Synthetic Driver A')
        self.assertEqual(created['assigned_vehicle_label'], 'Synthetic Vehicle A')
        self.assertEqual(created['monthly_cap_litres'], 1000.0)
        self.assertEqual(created['status'], 'active')
        self.assertTrue(created['is_active'])
        self.assertFalse(created['is_blocked'])
        self.assertFalse(created['is_cancelled'])
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['created_by'], ACTOR)
        self.assertEqual(created['created_at'], '2026-08-15T09:00:00+00:00')
        self.assertEqual(created['updated_by'], ACTOR)
        self.assertEqual(created['updated_at'], '2026-08-15T09:00:00+00:00')
        self.assertIsNone(created['blocked_by'])
        self.assertIsNone(created['blocked_at'])
        self.assertIsNone(created['unblocked_by'])
        self.assertIsNone(created['unblocked_at'])
        self.assertIsNone(created['cancelled_by'])
        self.assertIsNone(created['cancelled_at'])
        self.assertTrue(created['card_label_only'])
        self.assertFalse(created['pan_stored'])
        self.assertFalse(created['card_number_stored'])
        self.assertFalse(created['fuel_movement_performed'])
        self.assertEqual(created['external_calls'], 0)
        self.assertNotIn('card_number', created)
        self.assertNotIn('pan', created)
        self.assertEqual(len(created['audit_events']), 1)
        event = created['audit_events'][0]
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['card_id'], created['card_id'])
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], '2026-08-15T09:00:00+00:00')
        self.assertEqual(event['detail'], {'after': self.snapshot(created)})
        self.assertEqual(self.store.get_card(TENANT_A, created['card_id']),
                         created)
        self.assertEqual(self.store.list_cards(TENANT_A), [created])
        history = self.store.list_history(TENANT_A)
        self.assertEqual(history, [event])
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(self.store.get_history(
            TENANT_A, event['event_id']), event)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        # Unknown/PAN/card-number kwargs are rejected by the API signature.
        with self.assertRaises(TypeError):
            self.store.create_card(
                TENANT_A, 'Another Card', assigned_driver_label=DRIVER,
                assigned_vehicle_label=VEHICLE, monthly_cap_litres=100,
                actor=ACTOR, card_number='4111111111111111')
        with self.assertRaises(TypeError):
            self.store.create_card(
                TENANT_A, 'Another Card', assigned_driver_label=DRIVER,
                assigned_vehicle_label=VEHICLE, monthly_cap_litres=100,
                actor=ACTOR, pan='4111111111111111')
        with self.assertRaises(TypeError):
            self.store.update_card(
                TENANT_A, created['card_id'], actor=ACTOR,
                card_number='4111111111111111')

        baseline_cards = self.store.list_cards(TENANT_A)
        baseline_history = self.store.list_history(TENANT_A)
        with self.assertRaises(pfc.FuelCardConflictError) as caught:
            self.create(card_label='  synthetic   card   a1  ')
        self.assertEqual(str(caught.exception),
                         'Fuel card label already exists for this tenant')
        self.assertEqual(self.store.list_cards(TENANT_A), baseline_cards)
        self.assertEqual(self.store.list_history(TENANT_A), baseline_history)
        other_tenant = self.create(
            TENANT_B, card_label='synthetic card a1')
        self.assertEqual(other_tenant['tenant_id'], TENANT_B)
        self.assertEqual(other_tenant['card_label'], 'synthetic card a1')
        same_driver = self.create(
            card_label='Synthetic Card A2', driver=DRIVER, vehicle=VEHICLE)
        self.assertEqual(same_driver['revision'], 1)
        self.assertEqual(len(self.store.list_cards(TENANT_A)), 2)

        baseline_cards = self.store.list_cards(TENANT_A)
        baseline_history = self.store.list_history(TENANT_A)
        bad_labels = (
            '', '   ', None, 123, 'l' * 121, 'bad\nlabel', SECRET_TEXT,
            '4111111111111111', '4111 1111 1111 1111',
            '4111-1111-1111-1111', '123456789012', '1234-5678-9012-3456',
        )
        for bad_label in bad_labels:
            with self.subTest(card_label=bad_label):
                with self.assertRaises(pfc.FuelCardValidationError) as caught:
                    self.create(card_label=bad_label)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                if isinstance(bad_label, str) and any(
                        ch.isdigit() for ch in bad_label):
                    self.assertNotIn('4111', str(caught.exception))
                    self.assertNotIn('123456789012', str(caught.exception))
        for field in ('driver', 'vehicle'):
            for bad_label in (
                '', '   ', None, 123, 'l' * 161, 'bad\nlabel', SECRET_TEXT,
                '4111111111111111', '4111 1111 1111 1111',
                '4111-1111-1111-1111',
            ):
                with self.subTest(field=field, label=bad_label):
                    with self.assertRaises(pfc.FuelCardValidationError) as caught:
                        self.create(card_label='Bad Label Probe Card',
                                    **{field: bad_label})
                    self.assertNotIn(SECRET_MARKER, str(caught.exception))
                    if isinstance(bad_label, str) and '4111' in bad_label:
                        self.assertNotIn('4111', str(caught.exception))
        for bad_cap in (0, -1, True, '1000', None, float('nan'),
                        float('inf'), 10 ** 400, pfc.MAX_LITRES + 1,
                        SECRET_TEXT):
            with self.subTest(cap=bad_cap):
                with self.assertRaises(pfc.FuelCardValidationError) as caught:
                    self.create(card_label='Bad Cap Probe Card', cap=bad_cap)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           't' * 201, 123):
            with self.assertRaises(pfc.FuelCardValidationError):
                self.create(tenant=bad_tenant, card_label='Bad Tenant Card')
        for bad_actor in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                          SECRET_TEXT):
            with self.subTest(actor=bad_actor):
                with self.assertRaises(pfc.FuelCardValidationError) as caught:
                    self.create(card_label='Bad Actor Probe Card',
                                actor=bad_actor)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in (True, 'not-a-date', datetime(2026, 8, 1),
                       float('nan'), SECRET_TEXT):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.create(card_label='Bad At Probe Card', at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.list_cards(TENANT_A), baseline_cards)
        self.assertEqual(self.store.list_history(TENANT_A), baseline_history)

    def test_update_card_uniqueness_reassign_cap_and_validation(self):
        first = self.create(card_label='Card One', driver='Driver One',
                            vehicle='Vehicle One', cap=1000)
        second = self.create(card_label='Card Two', driver='Driver Two',
                             vehicle='Vehicle Two', cap=500)
        updated = self.store.update_card(
            TENANT_A, first['card_id'], actor=ACTOR_B,
            card_label='  Card One Renamed  ',
            assigned_driver_label=' Driver Two ',
            assigned_vehicle_label=' Vehicle Two ',
            monthly_cap_litres=1500, reason='Synthetic reassignment',
            at='2026-08-15T10:00:00Z')
        self.assertEqual(updated['card_label'], 'Card One Renamed')
        self.assertEqual(updated['assigned_driver_label'], 'Driver Two')
        self.assertEqual(updated['assigned_vehicle_label'], 'Vehicle Two')
        self.assertEqual(updated['monthly_cap_litres'], 1500.0)
        self.assertEqual(updated['status'], 'active')
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['created_by'], ACTOR)
        self.assertEqual(updated['created_at'], '2026-08-15T09:00:00+00:00')
        self.assertEqual(updated['updated_by'], ACTOR_B)
        self.assertEqual(updated['updated_at'], '2026-08-15T10:00:00+00:00')
        self.assertEqual([e['action'] for e in updated['audit_events']],
                         ['created', 'updated'])
        self.assertEqual(updated['audit_events'][1]['detail'], {
            'before': self.snapshot(first),
            'after': self.snapshot(updated),
            'changes': {
                'card_label': {'from': 'Card One', 'to': 'Card One Renamed'},
                'assigned_driver_label': {'from': 'Driver One', 'to': 'Driver Two'},
                'assigned_vehicle_label': {'from': 'Vehicle One', 'to': 'Vehicle Two'},
                'monthly_cap_litres': {'from': 1000.0, 'to': 1500.0},
            },
            'reason': 'Synthetic reassignment',
            'revision': 2,
        })
        cap_change = self.store.update_card(
            TENANT_A, first['card_id'], actor=ACTOR,
            monthly_cap_litres=250, at='2026-08-15T10:05:00Z')
        self.assertEqual(cap_change['monthly_cap_litres'], 250.0)
        self.assertEqual(cap_change['revision'], 3)
        self.assertEqual(cap_change['audit_events'][-1]['detail']['changes'], {
            'monthly_cap_litres': {'from': 1500.0, 'to': 250.0}})
        self.assertEqual(self.store.get_card(TENANT_A, second['card_id']),
                         second)

        before = self.store.get_card(TENANT_A, first['card_id'])
        history_before = self.store.list_history(TENANT_A)
        with self.assertRaises(pfc.FuelCardConflictError) as caught:
            self.store.update_card(
                TENANT_A, second['card_id'], actor=ACTOR,
                card_label=' card one renamed ')
        self.assertEqual(str(caught.exception),
                         'Fuel card label already exists for this tenant')
        with self.assertRaises(pfc.FuelCardValidationError) as caught:
            self.store.update_card(TENANT_A, first['card_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Fuel card update must change at least one field')
        with self.assertRaises(pfc.FuelCardValidationError) as caught:
            self.store.update_card(
                TENANT_A, first['card_id'], actor=ACTOR,
                card_label=before['card_label'],
                assigned_driver_label=before['assigned_driver_label'],
                assigned_vehicle_label=before['assigned_vehicle_label'],
                monthly_cap_litres=before['monthly_cap_litres'])
        self.assertEqual(str(caught.exception),
                         'Fuel card update must change at least one field')
        for kwargs in (
            {'card_label': ''}, {'card_label': '   '},
            {'card_label': SECRET_TEXT},
            {'card_label': '4111111111111111'},
            {'assigned_driver_label': SECRET_TEXT},
            {'assigned_driver_label': '4111 1111 1111 1111'},
            {'assigned_vehicle_label': ''},
            {'assigned_vehicle_label': SECRET_TEXT},
            {'monthly_cap_litres': 0}, {'monthly_cap_litres': -1},
            {'monthly_cap_litres': '250'}, {'monthly_cap_litres': float('nan')},
            {'monthly_cap_litres': SECRET_TEXT},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pfc.FuelCardValidationError) as caught:
                    self.store.update_card(
                        TENANT_A, first['card_id'], actor=ACTOR, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                          SECRET_TEXT):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.store.update_card(
                    TENANT_A, first['card_id'], actor=bad_actor,
                    monthly_cap_litres=300)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_reason in (123, 'bad\nreason', SECRET_TEXT, 'r' * 501):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.store.update_card(
                    TENANT_A, first['card_id'], actor=ACTOR,
                    monthly_cap_litres=300, reason=bad_reason)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in ('bad', datetime(2026, 8, 1), float('nan'), True,
                       SECRET_TEXT):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.store.update_card(
                    TENANT_A, first['card_id'], actor=ACTOR,
                    monthly_cap_litres=300, at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        missing = 'fcd_' + 'f' * 24
        with self.assertRaises(pfc.FuelCardNotFoundError) as caught:
            self.store.update_card(
                TENANT_A, missing, actor=ACTOR, monthly_cap_litres=300)
        self.assertEqual(str(caught.exception), 'Fuel card not found')
        with self.assertRaises(pfc.FuelCardValidationError):
            self.store.update_card(
                TENANT_A, 'bad card id', actor=ACTOR, monthly_cap_litres=300)
        self.assertEqual(self.store.get_card(TENANT_A, first['card_id']),
                         before)
        self.assertEqual(self.store.list_history(TENANT_A), history_before)

    def test_lifecycle_block_unblock_cancel_and_posting_gate(self):
        card = self.create(card_label='Lifecycle Card', cap=1000)
        first_posting = self.posting(
            card['card_id'], litres=100, posted_at='2026-08-05T00:00:00Z')
        self.assertEqual(first_posting['posted_month'], '2026-08')
        blocked = self.store.block_card(
            TENANT_A, card['card_id'], actor=ACTOR_B,
            reason='Synthetic blocked', at='2026-08-15T10:00:00Z')
        self.assertEqual(blocked['status'], 'blocked')
        self.assertTrue(blocked['is_blocked'])
        self.assertFalse(blocked['is_active'])
        self.assertEqual(blocked['revision'], 2)
        self.assertEqual(blocked['blocked_by'], ACTOR_B)
        self.assertEqual(blocked['blocked_at'],
                         '2026-08-15T10:00:00+00:00')
        self.assertIsNone(blocked['unblocked_by'])
        self.assertIsNone(blocked['cancelled_by'])
        self.assertEqual([e['action'] for e in blocked['audit_events']],
                         ['created', 'usage_posted', 'blocked'])
        self.assertEqual(blocked['audit_events'][-1]['detail'], {
            'before': self.snapshot(card),
            'after': self.snapshot(blocked),
            'reason': 'Synthetic blocked',
            'revision': 2,
        })
        blocked_before = self.store.get_card(TENANT_A, card['card_id'])
        blocked_history = self.store.list_history(TENANT_A)
        with self.assertRaises(pfc.FuelCardConflictError) as caught:
            self.store.block_card(TENANT_A, card['card_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception), 'Fuel card is already blocked')
        with self.assertRaises(pfc.FuelCardStateError) as caught:
            self.posting(
                card['card_id'], litres=50,
                posted_at='2026-08-06T00:00:00Z')
        self.assertEqual(str(caught.exception),
                         'Blocked fuel card cannot accept usage postings')
        self.assertEqual(self.store.get_card(TENANT_A, card['card_id']),
                         blocked_before)
        self.assertEqual(self.store.list_history(TENANT_A), blocked_history)
        upd = self.store.update_card(
            TENANT_A, card['card_id'], actor=ACTOR,
            monthly_cap_litres=2000, reason='Synthetic cap while blocked',
            at='2026-08-15T10:30:00Z')
        self.assertEqual(upd['status'], 'blocked')
        self.assertEqual(upd['monthly_cap_litres'], 2000.0)
        self.assertEqual(upd['revision'], 3)
        with self.assertRaises(pfc.FuelCardStateError):
            self.posting(card['card_id'], litres=50)
        unblocked = self.store.unblock_card(
            TENANT_A, card['card_id'], actor=ACTOR,
            reason='Synthetic unblocked', at='2026-08-15T11:00:00Z')
        self.assertEqual(unblocked['status'], 'active')
        self.assertTrue(unblocked['is_active'])
        self.assertEqual(unblocked['revision'], 4)
        self.assertEqual(unblocked['unblocked_by'], ACTOR)
        self.assertEqual(unblocked['unblocked_at'],
                         '2026-08-15T11:00:00+00:00')
        self.assertEqual(unblocked['blocked_by'], ACTOR_B)
        self.assertEqual([e['action'] for e in unblocked['audit_events']], [
            'created', 'usage_posted', 'blocked', 'updated', 'unblocked'])
        unblocked_before = self.store.get_card(TENANT_A, card['card_id'])
        unblocked_history = self.store.list_history(TENANT_A)
        with self.assertRaises(pfc.FuelCardConflictError) as caught:
            self.store.unblock_card(TENANT_A, card['card_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception), 'Fuel card is already active')
        self.assertEqual(self.store.get_card(TENANT_A, card['card_id']),
                         unblocked_before)
        self.assertEqual(self.store.list_history(TENANT_A), unblocked_history)
        second_posting = self.posting(
            card['card_id'], litres=200, actor=ACTOR_B,
            posted_at='2026-08-06T00:00:00Z')
        self.assertEqual(second_posting['litres'], 200.0)
        blocked_again = self.store.block_card(
            TENANT_A, card['card_id'], actor=ACTOR,
            reason='Synthetic block again', at='2026-08-15T11:30:00Z')
        self.assertEqual(blocked_again['status'], 'blocked')
        self.assertEqual(blocked_again['revision'], 5)
        cancelled = self.store.cancel_card(
            TENANT_A, card['card_id'], actor=ACTOR_B,
            reason='Synthetic cancelled', at='2026-08-15T12:00:00Z')
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertTrue(cancelled['is_cancelled'])
        self.assertFalse(cancelled['is_active'])
        self.assertFalse(cancelled['is_blocked'])
        self.assertEqual(cancelled['revision'], 6)
        self.assertEqual(cancelled['cancelled_by'], ACTOR_B)
        self.assertEqual(cancelled['cancelled_at'],
                         '2026-08-15T12:00:00+00:00')
        self.assertEqual([e['action'] for e in cancelled['audit_events']], [
            'created', 'usage_posted', 'blocked', 'updated', 'unblocked',
            'usage_posted', 'blocked', 'cancelled'])
        cancelled_before = self.store.get_card(TENANT_A, card['card_id'])
        cancelled_history = self.store.list_history(TENANT_A)
        with self.assertRaises(pfc.FuelCardConflictError) as caught:
            self.store.cancel_card(
                TENANT_A, card['card_id'], actor=ACTOR_B)
        self.assertEqual(str(caught.exception),
                         'Fuel card is already cancelled')
        with self.assertRaises(pfc.FuelCardStateError) as caught:
            self.store.update_card(
                TENANT_A, card['card_id'], actor=ACTOR,
                monthly_cap_litres=3000)
        self.assertEqual(str(caught.exception),
                         'Cancelled fuel card cannot be updated')
        with self.assertRaises(pfc.FuelCardStateError) as caught:
            self.store.block_card(
                TENANT_A, card['card_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Cancelled fuel card cannot be blocked')
        with self.assertRaises(pfc.FuelCardStateError) as caught:
            self.store.unblock_card(
                TENANT_A, card['card_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Cancelled fuel card cannot be unblocked')
        with self.assertRaises(pfc.FuelCardStateError) as caught:
            self.posting(card['card_id'], litres=50)
        self.assertEqual(str(caught.exception),
                         'Cancelled fuel card cannot accept usage postings')
        self.assertEqual(self.store.get_card(TENANT_A, card['card_id']),
                         cancelled_before)
        self.assertEqual(self.store.list_history(TENANT_A), cancelled_history)
        self.assertEqual(len(self.store.list_usage_postings(
            TENANT_A, card_id=card['card_id'])), 2)
        self.assertFalse(hasattr(self.store, 'delete_card'))
        report = self.store.card_utilisation(
            TENANT_A, card['card_id'], month='2026-08', at='2026-08-20T00:00:00Z')
        self.assertEqual(report['status'], 'cancelled')
        self.assertEqual(report['monthly_cap_litres'], 2000.0)
        self.assertEqual(report['used_litres'], 300.0)
        self.assertEqual(report['posting_count'], 2)
        self.assertTrue(report['within_cap'])

        # Direct active -> cancelled is allowed.
        direct = self.create(card_label='Direct Cancel Card')
        direct_cancelled = self.store.cancel_card(
            TENANT_A, direct['card_id'], actor=ACTOR,
            at='2026-08-15T12:30:00Z')
        self.assertEqual(direct_cancelled['status'], 'cancelled')
        self.assertEqual(direct_cancelled['revision'], 2)
        self.assertEqual([e['action'] for e in direct_cancelled['audit_events']],
                         ['created', 'cancelled'])

    def test_usage_postings_cap_utilisation_months_pure_math_and_lists(self):
        self.assertEqual(pfc.compute_cap_utilisation(1000, 250), {
            'monthly_cap_litres': 1000.0,
            'used_litres': 250.0,
            'remaining_litres': 750.0,
            'over_cap_litres': 0.0,
            'utilisation_percent': 25.0,
            'within_cap': True,
            'over_cap': False,
        })
        self.assertEqual(pfc.compute_cap_utilisation(1000, 1000), {
            'monthly_cap_litres': 1000.0,
            'used_litres': 1000.0,
            'remaining_litres': 0.0,
            'over_cap_litres': 0.0,
            'utilisation_percent': 100.0,
            'within_cap': True,
            'over_cap': False,
        })
        self.assertEqual(pfc.compute_cap_utilisation(1000, 1250), {
            'monthly_cap_litres': 1000.0,
            'used_litres': 1250.0,
            'remaining_litres': 0.0,
            'over_cap_litres': 250.0,
            'utilisation_percent': 125.0,
            'within_cap': False,
            'over_cap': True,
        })
        zero = pfc.compute_cap_utilisation(1000, 0)
        self.assertEqual(zero['used_litres'], 0.0)
        self.assertEqual(zero['remaining_litres'], 1000.0)
        self.assertEqual(zero['utilisation_percent'], 0.0)
        self.assertTrue(zero['within_cap'])
        third = pfc.compute_cap_utilisation(3, 2)
        self.assertEqual(third['utilisation_percent'], 66.666667)
        self.assertEqual(third['remaining_litres'], 1.0)
        over = pfc.compute_cap_utilisation(1000, 1000.1234567)
        self.assertEqual(over['used_litres'], 1000.123457)
        self.assertEqual(over['over_cap_litres'], 0.123457)
        self.assertEqual(over['remaining_litres'], 0.0)
        self.assertEqual(over['utilisation_percent'], 100.012346)
        self.assertFalse(over['within_cap'])
        self.assertTrue(over['over_cap'])
        for cap, used in (
            (0, 0), (-1, 0), (True, 0), ('1000', 0), (None, 0),
            (float('nan'), 0), (float('inf'), 0), (10 ** 400, 0),
            (pfc.MAX_LITRES + 1, 0), (1000, -1), (1000, True),
            (1000, '0'), (1000, None), (1000, float('nan')),
            (1000, float('inf')), (1000, 10 ** 400),
            (1000, pfc.MAX_LITRES + 1), (SECRET_TEXT, 0), (1000, SECRET_TEXT),
        ):
            with self.subTest(cap=cap, used=used):
                with self.assertRaises(pfc.FuelCardValidationError) as caught:
                    pfc.compute_cap_utilisation(cap, used)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        card_a = self.create(card_label='Card A', driver='Driver A',
                             vehicle='Vehicle A', cap=1000)
        card_b = self.create(card_label='Card B', driver='Driver B',
                             vehicle='Vehicle B', cap=100)
        card_c = self.create(card_label='Card C', driver='Driver C',
                             vehicle='Vehicle C', cap=1000)
        card_d = self.create(card_label='Card D', driver='Driver D',
                             vehicle='Vehicle D', cap=1000)
        p1 = self.posting(
            card_a['card_id'], litres=200, actor=ACTOR,
            posted_at='2026-08-01T00:00:00Z')
        self.assertEqual(p1['litres'], 200.0)
        self.assertEqual(p1['posted_at'], '2026-08-01T00:00:00+00:00')
        self.assertEqual(p1['posted_month'], '2026-08')
        self.assertEqual(p1['recorded_at'], '2026-08-15T09:00:00+00:00')
        self.assertEqual(p1['recorded_by'], ACTOR)
        self.assertFalse(p1['fuel_movement_performed'])
        self.assertEqual(p1['external_calls'], 0)
        self.assertRegex(p1['posting_id'], r'^fcu_[0-9a-f]{24}$')
        p2 = self.posting(
            card_a['card_id'], litres=300, actor=ACTOR_B,
            posted_at='2026-08-31T23:59:59Z', at='2026-08-15T09:05:00Z')
        self.assertEqual(p2['recorded_at'], '2026-08-15T09:05:00+00:00')
        self.assertEqual(p2['posted_month'], '2026-08')
        p3 = self.posting(
            card_a['card_id'], litres=700, actor=ACTOR,
            at='2026-09-01T00:00:00Z')
        self.assertEqual(p3['posted_at'], '2026-09-01T00:00:00+00:00')
        self.assertEqual(p3['recorded_at'], '2026-09-01T00:00:00+00:00')
        self.assertEqual(p3['posted_month'], '2026-09')
        p_b = self.posting(
            card_b['card_id'], litres=150, posted_at='2026-08-10T12:00:00Z')
        p_c = self.posting(
            card_c['card_id'], litres=1000, posted_at='2026-08-05T00:00:00Z')
        self.assertEqual(p_b['litres'], 150.0)
        self.assertEqual(p_c['litres'], 1000.0)

        # Postings do not mutate card revision/updated metadata, but append
        # usage_posted audit events.
        card_a_after = self.store.get_card(TENANT_A, card_a['card_id'])
        self.assertEqual(card_a_after['revision'], 1)
        self.assertEqual(card_a_after['updated_at'], card_a['updated_at'])
        self.assertEqual([e['action'] for e in card_a_after['audit_events']], [
            'created', 'usage_posted', 'usage_posted', 'usage_posted'])
        self.assertEqual(card_a_after['audit_events'][1]['detail'],
                         {'posting': p1})
        self.assertEqual(card_a_after['audit_events'][2]['detail'],
                         {'posting': p2})
        self.assertEqual(card_a_after['audit_events'][3]['detail'],
                         {'posting': p3})

        report_a = self.store.card_utilisation(
            TENANT_A, card_a['card_id'], at='2026-08-20T00:00:00Z')
        self.assertEqual(report_a, {
            'tenant_id': TENANT_A,
            'card_id': card_a['card_id'],
            'card_label': 'Card A',
            'assigned_driver_label': 'Driver A',
            'assigned_vehicle_label': 'Vehicle A',
            'status': 'active',
            'month': '2026-08',
            'month_start': '2026-08-01T00:00:00+00:00',
            'month_end': '2026-09-01T00:00:00+00:00',
            'monthly_cap_litres': 1000.0,
            'used_litres': 500.0,
            'remaining_litres': 500.0,
            'over_cap_litres': 0.0,
            'utilisation_percent': 50.0,
            'within_cap': True,
            'over_cap': False,
            'posting_count': 2,
            'checked_at': '2026-08-20T00:00:00+00:00',
            'card_label_only': True,
            'pan_stored': False,
            'card_number_stored': False,
            'fuel_movement_performed': False,
            'external_calls': 0,
        })
        report_a_sept = self.store.card_utilisation(
            TENANT_A, card_a['card_id'], month='2026-09',
            at='2026-08-20T00:00:00Z')
        self.assertEqual(report_a_sept['used_litres'], 700.0)
        self.assertEqual(report_a_sept['remaining_litres'], 300.0)
        self.assertEqual(report_a_sept['utilisation_percent'], 70.0)
        self.assertEqual(report_a_sept['posting_count'], 1)
        self.assertEqual(report_a_sept['month_start'],
                         '2026-09-01T00:00:00+00:00')
        self.assertEqual(report_a_sept['month_end'],
                         '2026-10-01T00:00:00+00:00')
        report_a_july = self.store.card_utilisation(
            TENANT_A, card_a['card_id'], month='2026-07',
            at='2026-08-20T00:00:00Z')
        self.assertEqual(report_a_july['used_litres'], 0.0)
        self.assertEqual(report_a_july['posting_count'], 0)
        self.assertTrue(report_a_july['within_cap'])
        # Default month derives from injected clock.
        self.clock[0] = datetime(2026, 8, 20, 0, 0, tzinfo=UTC)
        self.assertEqual(
            self.store.card_utilisation(TENANT_A, card_a['card_id']),
            report_a)
        report_b = self.store.card_utilisation(
            TENANT_A, card_b['card_id'], month='2026-08',
            at='2026-08-20T00:00:00Z')
        self.assertEqual(report_b['used_litres'], 150.0)
        self.assertEqual(report_b['remaining_litres'], 0.0)
        self.assertEqual(report_b['over_cap_litres'], 50.0)
        self.assertEqual(report_b['utilisation_percent'], 150.0)
        self.assertFalse(report_b['within_cap'])
        self.assertTrue(report_b['over_cap'])
        report_c = self.store.card_utilisation(
            TENANT_A, card_c['card_id'], month='2026-08',
            at='2026-08-20T00:00:00Z')
        self.assertEqual(report_c['used_litres'], 1000.0)
        self.assertEqual(report_c['remaining_litres'], 0.0)
        self.assertEqual(report_c['over_cap_litres'], 0.0)
        self.assertEqual(report_c['utilisation_percent'], 100.0)
        self.assertTrue(report_c['within_cap'])
        self.assertFalse(report_c['over_cap'])
        report_d = self.store.card_utilisation(
            TENANT_A, card_d['card_id'], month='2026-08',
            at='2026-08-20T00:00:00Z')
        self.assertEqual(report_d['used_litres'], 0.0)
        self.assertEqual(report_d['remaining_litres'], 1000.0)
        self.assertEqual(report_d['utilisation_percent'], 0.0)
        self.assertEqual(report_d['posting_count'], 0)
        self.assertTrue(report_d['within_cap'])
        self.assertFalse(report_d['over_cap'])

        reports = self.store.list_utilisation(
            TENANT_A, month='2026-08', at='2026-08-20T00:00:00Z')
        self.assertEqual(reports, [report_a, report_b, report_c, report_d])
        self.assertEqual(
            self.store.list_utilisation(
                TENANT_A, month='2026-08', status='active', limit=2,
                at='2026-08-20T00:00:00Z'),
            [report_a, report_b])
        self.assertEqual(
            self.store.list_utilisation(
                TENANT_A, month='2026-08', limit=2, offset=1,
                at='2026-08-20T00:00:00Z'),
            [report_b, report_c])
        self.assertEqual(
            self.store.list_utilisation(
                TENANT_A, month='2026-08', limit=0,
                at='2026-08-20T00:00:00Z'),
            [report_a])
        self.assertEqual(
            self.store.list_utilisation(
                TENANT_A, month='2026-08', offset=999,
                at='2026-08-20T00:00:00Z'), [])

        # Posting list filters, chronological ordering, pagination, lookup.
        self.assertEqual(
            [item['posting_id'] for item in self.store.list_usage_postings(
                TENANT_A, card_id=card_a['card_id'])],
            [p1['posting_id'], p2['posting_id'], p3['posting_id']])
        self.assertEqual(
            [item['posting_id'] for item in self.store.list_usage_postings(
                TENANT_A, card_id=card_a['card_id'], month='2026-08')],
            [p1['posting_id'], p2['posting_id']])
        self.assertEqual(
            [item['posting_id'] for item in self.store.list_usage_postings(
                TENANT_A, card_id=card_b['card_id'], month='2026-08')],
            [p_b['posting_id']])
        self.assertEqual(
            self.store.list_usage_postings(
                TENANT_A, card_id=card_a['card_id'], limit=1, offset=1),
            [p2])
        self.assertEqual(
            self.store.list_usage_postings(
                TENANT_A, card_id=card_a['card_id'], limit=0),
            [p1])
        self.assertEqual(
            self.store.list_usage_postings(
                TENANT_A, card_id=card_a['card_id'], limit=1, offset=999),
            [])
        self.assertEqual(
            self.store.get_usage_posting(TENANT_A, p1['posting_id']), p1)
        self.assertIsNone(self.store.get_usage_posting(
            TENANT_A, 'fcu_' + 'f' * 24))

        # Invalid posting/query inputs never mutate postings/history.
        postings_before = self.store.list_usage_postings(TENANT_A)
        history_before = self.store.list_history(TENANT_A)
        with self.assertRaises(pfc.FuelCardNotFoundError) as caught:
            self.posting('fcd_' + 'f' * 24, litres=1)
        self.assertEqual(str(caught.exception), 'Fuel card not found')
        with self.assertRaises(pfc.FuelCardValidationError):
            self.posting('bad card id', litres=1)
        for bad_litres in (0, -1, True, '10', None, float('nan'),
                           float('inf'), 10 ** 400, pfc.MAX_LITRES + 1,
                           SECRET_TEXT):
            with self.subTest(litres=bad_litres):
                with self.assertRaises(pfc.FuelCardValidationError) as caught:
                    self.posting(card_a['card_id'], litres=bad_litres)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                          SECRET_TEXT):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.posting(card_a['card_id'], litres=1, actor=bad_actor)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in (datetime(2026, 8, 10), 'bad',
                       float('nan'), True, SECRET_TEXT):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.posting(card_a['card_id'], litres=1, at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.posting(card_a['card_id'], litres=1, posted_at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_month in ('2026-13', '2026-8', '202608', '2026-00', '',
                          202608, SECRET_TEXT):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.store.card_utilisation(
                    TENANT_A, card_a['card_id'], month=bad_month)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.store.list_utilisation(
                    TENANT_A, month=bad_month)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                self.store.list_usage_postings(TENANT_A, month=bad_month)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pfc.FuelCardValidationError):
            self.store.list_utilisation(TENANT_A, status='open')
        self.assertEqual(self.store.list_usage_postings(TENANT_A),
                         postings_before)
        self.assertEqual(self.store.list_history(TENANT_A), history_before)

    def test_strict_tenant_isolation_same_ids_filters_and_history(self):
        isolated_path = Path(self.tmp.name) / 'tenant-isolation.sqlite3'
        ids = iter([
            'fcd_' + 'a' * 24,  # tenant A card1
            'fcd_' + 'a' * 24,  # tenant B card1 same id
            'fcd_' + 'b' * 24,  # tenant A card2
            'fcd_' + 'c' * 24,  # tenant B card2
            'fcu_' + 'a' * 24,  # tenant A card1 posting
            'fcu_' + 'a' * 24,  # tenant B card1 posting same id
            'fcu_' + 'b' * 24,  # tenant A card2 posting
            'fcu_' + 'c' * 24,  # tenant B card2 posting
            'fcu_' + 'd' * 24,  # unused ids for failed foreign posting calls
            'fcu_' + 'e' * 24,
            'fcu_' + 'f' * 24,
        ])
        store = pfc.PilotFuelCardRegistry(
            isolated_path, now=lambda: datetime(2026, 8, 15, 9, 0, tzinfo=UTC),
            id_generator=lambda prefix: next(ids))
        self.addCleanup(store.close)
        a_card1 = store.create_card(
            TENANT_A, 'Card 1', assigned_driver_label='Driver Shared',
            assigned_vehicle_label='Vehicle Shared', monthly_cap_litres=1000,
            actor=ACTOR)
        b_card1 = store.create_card(
            TENANT_B, 'Card 1', assigned_driver_label='Driver Shared',
            assigned_vehicle_label='Vehicle Shared', monthly_cap_litres=2000,
            actor=ACTOR_B)
        a_card2 = store.create_card(
            TENANT_A, 'Card 2', assigned_driver_label='Driver Two',
            assigned_vehicle_label='Vehicle Two', monthly_cap_litres=1000,
            actor=ACTOR)
        b_card2 = store.create_card(
            TENANT_B, 'Card 2', assigned_driver_label='Driver B2',
            assigned_vehicle_label='Vehicle B2', monthly_cap_litres=1000,
            actor=ACTOR_B)
        self.assertEqual(a_card1['card_id'], b_card1['card_id'])
        self.assertEqual(
            [item['card_id'] for item in store.list_cards(TENANT_A)],
            [a_card1['card_id'], a_card2['card_id']])
        self.assertEqual(
            [item['card_id'] for item in store.list_cards(TENANT_B)],
            [b_card1['card_id'], b_card2['card_id']])
        a_posting1 = store.add_usage_posting(
            TENANT_A, a_card1['card_id'], litres=100, actor=ACTOR,
            posted_at='2026-08-05T00:00:00Z')
        b_posting1 = store.add_usage_posting(
            TENANT_B, b_card1['card_id'], litres=400, actor=ACTOR_B,
            posted_at='2026-08-05T00:00:00Z')
        a_posting2 = store.add_usage_posting(
            TENANT_A, a_card2['card_id'], litres=250, actor=ACTOR,
            posted_at='2026-08-05T00:00:00Z')
        b_posting2 = store.add_usage_posting(
            TENANT_B, b_card2['card_id'], litres=50, actor=ACTOR_B,
            posted_at='2026-08-05T00:00:00Z')
        self.assertEqual(a_posting1['posting_id'], b_posting1['posting_id'])
        self.assertEqual(a_posting1['card_id'], b_posting1['card_id'])
        self.assertEqual(a_posting1['litres'], 100.0)
        self.assertEqual(b_posting1['litres'], 400.0)
        self.assertEqual(store.get_usage_posting(
            TENANT_A, a_posting1['posting_id']), a_posting1)
        self.assertEqual(store.get_usage_posting(
            TENANT_B, b_posting1['posting_id']), b_posting1)
        self.assertEqual(
            [item['posting_id'] for item in store.list_usage_postings(
                TENANT_A, card_id=a_card1['card_id'])],
            [a_posting1['posting_id']])
        self.assertEqual(
            [item['posting_id'] for item in store.list_usage_postings(
                TENANT_B, card_id=b_card1['card_id'])],
            [b_posting1['posting_id']])
        self.assertEqual(
            store.list_usage_postings(TENANT_A, card_id=b_card2['card_id']), [])
        self.assertEqual(
            store.list_usage_postings(TENANT_B, card_id=a_card2['card_id']), [])

        # Same card id and posting id have independent caps/utilisation.
        report_a = store.card_utilisation(
            TENANT_A, a_card1['card_id'], month='2026-08',
            at='2026-08-20T00:00:00Z')
        report_b = store.card_utilisation(
            TENANT_B, b_card1['card_id'], month='2026-08',
            at='2026-08-20T00:00:00Z')
        self.assertEqual(report_a['monthly_cap_litres'], 1000.0)
        self.assertEqual(report_a['used_litres'], 100.0)
        self.assertEqual(report_a['utilisation_percent'], 10.0)
        self.assertEqual(report_b['monthly_cap_litres'], 2000.0)
        self.assertEqual(report_b['used_litres'], 400.0)
        self.assertEqual(report_b['utilisation_percent'], 20.0)
        self.assertEqual(store.list_utilisation(
            TENANT_A, month='2026-08', at='2026-08-20T00:00:00Z'),
            [report_a, store.card_utilisation(
                TENANT_A, a_card2['card_id'], month='2026-08',
                at='2026-08-20T00:00:00Z')])
        self.assertEqual(store.list_utilisation(
            TENANT_A, month='2026-08', status='active', limit=1,
            at='2026-08-20T00:00:00Z'), [report_a])
        self.assertEqual(store.list_utilisation(
            TENANT_A, month='2026-08', limit=1, offset=1,
            at='2026-08-20T00:00:00Z'),
            [store.card_utilisation(
                TENANT_A, a_card2['card_id'], month='2026-08',
                at='2026-08-20T00:00:00Z')])
        self.assertEqual(store.list_utilisation(
            TENANT_A, month='2026-08', offset=999,
            at='2026-08-20T00:00:00Z'), [])

        # Filters and pagination on list_cards.
        self.assertEqual(
            [item['card_id'] for item in store.list_cards(
                TENANT_A, assigned_driver_label='  driver   shared  ')],
            [a_card1['card_id']])
        self.assertEqual(
            [item['card_id'] for item in store.list_cards(
                TENANT_A, assigned_vehicle_label='vehicle shared')],
            [a_card1['card_id']])
        self.assertEqual(store.list_cards(
            TENANT_A, assigned_driver_label='driver b2'), [])
        self.assertEqual(
            [item['card_id'] for item in store.list_cards(
                TENANT_B, assigned_driver_label='driver b2')],
            [b_card2['card_id']])
        self.assertEqual(len(store.list_cards(TENANT_A, status='active')), 2)
        self.assertEqual(store.list_cards(TENANT_A, status='cancelled'), [])
        self.assertEqual(store.list_cards(TENANT_A, limit=1),
                         [store.get_card(TENANT_A, a_card1['card_id'])])
        self.assertEqual(
            store.list_cards(TENANT_A, limit=1, offset=1),
            [store.get_card(TENANT_A, a_card2['card_id'])])
        self.assertEqual(
            store.list_cards(TENANT_A, limit=0),
            [store.get_card(TENANT_A, a_card1['card_id'])])
        self.assertEqual(store.list_cards(TENANT_A, offset=999), [])
        for bad_status in ('open', 'ACTIVE', '', 1):
            with self.assertRaises(pfc.FuelCardValidationError):
                store.list_cards(TENANT_A, status=bad_status)
        with self.assertRaises(pfc.FuelCardValidationError) as caught:
            store.list_cards(TENANT_A, assigned_driver_label=SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pfc.FuelCardValidationError) as caught:
            store.list_cards(TENANT_A, assigned_vehicle_label='4111111111111111')
        self.assertNotIn('4111111111111111', str(caught.exception))

        # Same card id independent on mutations/history.
        b_card1_before = store.get_card(TENANT_B, b_card1['card_id'])
        updated_a = store.update_card(
            TENANT_A, a_card1['card_id'], actor=ACTOR_B,
            assigned_driver_label='Driver Shared Updated',
            monthly_cap_litres=1500, at='2026-08-15T09:10:00Z')
        self.assertEqual(updated_a['revision'], 2)
        self.assertEqual(updated_a['monthly_cap_litres'], 1500.0)
        self.assertEqual(store.get_card(TENANT_B, b_card1['card_id']),
                         b_card1_before)
        self.assertEqual(store.get_card(TENANT_A, a_card1['card_id']),
                         updated_a)
        self.assertIsNone(store.get_card(TENANT_A, b_card2['card_id']))
        self.assertIsNone(store.get_card(TENANT_B, a_card2['card_id']))
        self.assertIsNone(store.card_utilisation(
            TENANT_A, b_card2['card_id']))
        self.assertIsNone(store.card_utilisation(
            TENANT_B, a_card2['card_id']))
        missing_card = 'fcd_' + 'f' * 24
        self.assertIsNone(store.get_card(TENANT_A, missing_card))
        self.assertIsNone(store.card_utilisation(TENANT_A, missing_card))

        # Foreign and missing ids are generic identical not-found, no writes.
        for tenant, target in ((TENANT_A, b_card2['card_id']),
                               (TENANT_A, missing_card),
                               (TENANT_B, a_card2['card_id'])):
            with self.subTest(tenant=tenant, target=target):
                cards_a = store.list_cards(TENANT_A)
                cards_b = store.list_cards(TENANT_B)
                history_a = store.list_history(TENANT_A)
                history_b = store.list_history(TENANT_B)
                postings_a = store.list_usage_postings(TENANT_A)
                postings_b = store.list_usage_postings(TENANT_B)
                with self.assertRaises(pfc.FuelCardNotFoundError) as caught:
                    store.update_card(
                        tenant, target, actor=ACTOR, monthly_cap_litres=1)
                self.assertEqual(str(caught.exception), 'Fuel card not found')
                self.assertEqual(caught.exception.status, 404)
                self.assertEqual(caught.exception.code, 'fuel_card_not_found')
                with self.assertRaises(pfc.FuelCardNotFoundError):
                    store.block_card(tenant, target, actor=ACTOR)
                with self.assertRaises(pfc.FuelCardNotFoundError):
                    store.unblock_card(tenant, target, actor=ACTOR)
                with self.assertRaises(pfc.FuelCardNotFoundError):
                    store.cancel_card(tenant, target, actor=ACTOR)
                with self.assertRaises(pfc.FuelCardNotFoundError):
                    store.add_usage_posting(
                        tenant, target, litres=1, actor=ACTOR)
                self.assertEqual(store.list_cards(TENANT_A), cards_a)
                self.assertEqual(store.list_cards(TENANT_B), cards_b)
                self.assertEqual(store.list_history(TENANT_A), history_a)
                self.assertEqual(store.list_history(TENANT_B), history_b)
                self.assertEqual(store.list_usage_postings(TENANT_A), postings_a)
                self.assertEqual(store.list_usage_postings(TENANT_B), postings_b)

        # History is tenant-isolated despite shared card ids/global event ids.
        events_a = store.list_history(TENANT_A)
        events_b = store.list_history(TENANT_B)
        self.assertEqual(len(events_a), 5)
        self.assertEqual(len(events_b), 4)
        shared_a = store.list_history(TENANT_A, card_id=b_card1['card_id'])
        shared_b = store.list_history(TENANT_B, card_id=b_card1['card_id'])
        self.assertEqual(len(shared_a), 3)
        self.assertEqual(len(shared_b), 2)
        self.assertTrue(all(e['tenant_id'] == TENANT_A for e in shared_a))
        self.assertTrue(all(e['tenant_id'] == TENANT_B for e in shared_b))
        self.assertEqual(store.list_history(
            TENANT_A, card_id=b_card2['card_id']), [])
        self.assertEqual(len(store.list_history(
            TENANT_A, action='usage_posted')), 2)
        self.assertEqual(len(store.list_history(
            TENANT_B, action='usage_posted')), 2)
        with self.assertRaises(pfc.FuelCardValidationError):
            store.list_history(TENANT_A, action='unknown')
        with self.assertRaises(pfc.FuelCardValidationError) as caught:
            store.list_history(TENANT_A, action=SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertIsNone(store.get_history(
            TENANT_A, events_b[-1]['event_id']))
        self.assertIsNone(store.get_history(
            TENANT_B, events_a[-1]['event_id']))
        self.assertEqual(store.list_history(TENANT_A, limit=1), events_a[:1])
        self.assertEqual(store.list_history(TENANT_A, limit=2, offset=1),
                         events_a[1:3])
        self.assertEqual(store.list_history(TENANT_A, limit=0), events_a[:1])
        self.assertEqual(store.list_history(TENANT_A, offset=999), [])
        self.assertEqual(store.list_audit(TENANT_A), events_a)
        self.assertEqual(store.get_history(TENANT_A, events_a[0]['event_id']),
                         events_a[0])
        self.assertIsNone(store.get_history(TENANT_B, 999999))
        for bad_event_id in (0, -1, True, '1', 1.0, None):
            with self.assertRaises(pfc.FuelCardValidationError):
                store.get_history(TENANT_A, bad_event_id)
        for bad_card_id in ('bad', '', ' fcd_' + 'a' * 24,
                            'fcd_' + 'G' * 24, 123, SECRET_TEXT):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                store.get_card(TENANT_A, bad_card_id)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_posting_id in ('bad', '', ' fcu_' + 'a' * 24,
                               'fcu_' + 'G' * 24, 123, SECRET_TEXT):
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                store.get_usage_posting(TENANT_A, bad_posting_id)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_persistence_reopen_triggers_determinism_no_external_errors(self):
        created = self.create(
            card_label='Persist Card', driver='Persist Driver',
            vehicle='Persist Vehicle', cap=1000)
        updated = self.store.update_card(
            TENANT_A, created['card_id'], actor=ACTOR_B,
            monthly_cap_litres=1500, reason='Synthetic cap update',
            at='2026-08-15T10:00:00Z')
        blocked = self.store.block_card(
            TENANT_A, created['card_id'], actor=ACTOR_B,
            reason='Synthetic block', at='2026-08-15T11:00:00Z')
        unblocked = self.store.unblock_card(
            TENANT_A, created['card_id'], actor=ACTOR,
            reason='Synthetic unblock', at='2026-08-15T12:00:00Z')
        posting = self.store.add_usage_posting(
            TENANT_A, created['card_id'], litres=300, actor=ACTOR,
            posted_at='2026-08-10T00:00:00Z',
            at='2026-08-15T13:00:00Z')
        cancelled = self.store.cancel_card(
            TENANT_A, created['card_id'], actor=ACTOR_B,
            reason='Synthetic cancel', at='2026-08-15T14:00:00Z')
        history = self.store.list_history(TENANT_A)
        self.assertEqual([e['action'] for e in history], [
            'created', 'updated', 'blocked', 'unblocked', 'usage_posted',
            'cancelled'])
        self.assertEqual(history[0]['detail'], {'after': self.snapshot(created)})
        self.assertEqual(history[1]['detail'], {
            'before': self.snapshot(created),
            'after': self.snapshot(updated),
            'changes': {
                'monthly_cap_litres': {'from': 1000.0, 'to': 1500.0}},
            'reason': 'Synthetic cap update',
            'revision': 2,
        })
        self.assertEqual(history[2]['detail'], {
            'before': self.snapshot(updated),
            'after': self.snapshot(blocked),
            'reason': 'Synthetic block',
            'revision': 3,
        })
        self.assertEqual(history[3]['detail'], {
            'before': self.snapshot(blocked),
            'after': self.snapshot(unblocked),
            'reason': 'Synthetic unblock',
            'revision': 4,
        })
        self.assertEqual(history[4]['detail'], {'posting': posting})
        self.assertEqual(history[5]['detail'], {
            'before': self.snapshot(unblocked),
            'after': self.snapshot(cancelled),
            'reason': 'Synthetic cancel',
            'revision': 5,
        })
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(cancelled['revision'], 5)
        self.assertEqual(cancelled['blocked_by'], ACTOR_B)
        self.assertEqual(cancelled['unblocked_by'], ACTOR)
        self.assertEqual(cancelled['cancelled_by'], ACTOR_B)
        self.assertEqual(self.store.get_card(TENANT_A, created['card_id']),
                         cancelled)
        report_at = '2026-08-20T00:00:00Z'
        report_before = self.store.card_utilisation(
            TENANT_A, created['card_id'], month='2026-08', at=report_at)
        self.assertEqual(report_before['status'], 'cancelled')
        self.assertEqual(report_before['used_litres'], 300.0)
        self.assertEqual(report_before['monthly_cap_litres'], 1500.0)
        self.assertEqual(report_before['utilisation_percent'], 20.0)
        self.assertEqual(report_before['posting_count'], 1)
        self.assertEqual(self.store.list_usage_postings(TENANT_A), [posting])
        self.store.close()

        reopened = pfc.PilotFuelCardRegistry(
            self.path, now=lambda: datetime(2026, 8, 20, 1, 0, tzinfo=UTC))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_card(TENANT_A, created['card_id']),
                         cancelled)
        self.assertEqual(reopened.list_cards(TENANT_A), [cancelled])
        self.assertEqual(reopened.list_usage_postings(TENANT_A), [posting])
        self.assertEqual(reopened.list_history(TENANT_A), history)
        self.assertEqual(reopened.card_utilisation(
            TENANT_A, created['card_id'], month='2026-08', at=report_at),
            report_before)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        raw = reopened.create_card(
            TENANT_A, 'Raw Card', assigned_driver_label='Raw Driver',
            assigned_vehicle_label='Raw Vehicle', monthly_cap_litres=500,
            actor=ACTOR, at='2026-08-15T15:00:00Z')
        cards_before = reopened.list_cards(TENANT_A)
        history_before = reopened.list_history(TENANT_A)
        postings_before = reopened.list_usage_postings(TENANT_A)
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pfc.CARDS_TABLE}')
            for column, value in (
                ('tenant_id', 'tampered'),
                ('card_id', 'fcd_' + 'e' * 24),
                ('created_by', 'tampered'),
                ('created_at', 1.0),
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(
                        f'UPDATE {pfc.CARDS_TABLE} SET {column}=? '
                        'WHERE tenant_id=? AND card_id=?',
                        (value, TENANT_A, raw['card_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfc.CARDS_TABLE} SET revision=1 '
                    'WHERE tenant_id=? AND card_id=?',
                    (TENANT_A, raw['card_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfc.CARDS_TABLE} SET revision=2, status=? '
                    'WHERE tenant_id=? AND card_id=?',
                    ('active', TENANT_A, raw['card_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfc.CARDS_TABLE} SET card_label=? '
                    'WHERE tenant_id=? AND card_id=?',
                    ('tampered', TENANT_A, cancelled['card_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfc.CARDS_TABLE} SET status=? '
                    'WHERE tenant_id=? AND card_id=?',
                    ('active', TENANT_A, cancelled['card_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfc.POSTINGS_TABLE} SET litres=? '
                    'WHERE tenant_id=? AND posting_id=?',
                    (999.0, TENANT_A, posting['posting_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pfc.POSTINGS_TABLE}')
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfc.HISTORY_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pfc.HISTORY_TABLE}')
        self.assertEqual(reopened.list_cards(TENANT_A), cards_before)
        self.assertEqual(reopened.list_history(TENANT_A), history_before)
        self.assertEqual(reopened.list_usage_postings(TENANT_A), postings_before)

        # No external calls + deterministic memory stores with date clock.
        marker = Path(self.tmp.name) / 'synthetic-fuel-card-target.txt'
        marker.write_text('SYNTHETIC-A370-NO-EXTERNAL-CALLS', encoding='utf-8')
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch('smtplib.SMTP',
                   side_effect=AssertionError('no smtp')):
            def fixed_id(prefix):
                return prefix + '9' * 24

            with pfc.PilotFuelCardRegistry(
                    ':memory:', now=lambda: date(2026, 8, 1),
                    id_generator=fixed_id) as one, \
                 pfc.PilotFuelCardRegistry(
                    ':memory:', now=lambda: date(2026, 8, 1),
                    id_generator=fixed_id) as two:
                a = one.create_card(
                    TENANT_A, 'Det Card', assigned_driver_label='Det Driver',
                    assigned_vehicle_label='Det Vehicle',
                    monthly_cap_litres=500, actor=ACTOR)
                b = two.create_card(
                    TENANT_A, 'Det Card', assigned_driver_label='Det Driver',
                    assigned_vehicle_label='Det Vehicle',
                    monthly_cap_litres=500, actor=ACTOR)
                self.assertEqual(a, b)
                self.assertEqual(a['card_id'], 'fcd_' + '9' * 24)
                self.assertEqual(a['created_at'], '2026-08-01T00:00:00+00:00')
                a2 = one.update_card(
                    TENANT_A, a['card_id'], actor=ACTOR_B,
                    monthly_cap_litres=750, at='2026-08-01T00:05:00Z')
                b2 = two.update_card(
                    TENANT_A, b['card_id'], actor=ACTOR_B,
                    monthly_cap_litres=750, at='2026-08-01T00:05:00Z')
                self.assertEqual(a2, b2)
                ap = one.add_usage_posting(
                    TENANT_A, a['card_id'], litres=250, actor=ACTOR,
                    posted_at='2026-08-10T00:00:00Z',
                    at='2026-08-01T00:10:00Z')
                bp = two.add_usage_posting(
                    TENANT_A, b['card_id'], litres=250, actor=ACTOR,
                    posted_at='2026-08-10T00:00:00Z',
                    at='2026-08-01T00:10:00Z')
                self.assertEqual(ap, bp)
                self.assertEqual(ap['posting_id'], 'fcu_' + '9' * 24)
                ab = one.block_card(
                    TENANT_A, a['card_id'], actor=ACTOR_B,
                    reason='Synthetic deterministic block',
                    at='2026-08-01T00:20:00Z')
                bb = two.block_card(
                    TENANT_A, b['card_id'], actor=ACTOR_B,
                    reason='Synthetic deterministic block',
                    at='2026-08-01T00:20:00Z')
                self.assertEqual(ab, bb)
                au = one.unblock_card(
                    TENANT_A, a['card_id'], actor=ACTOR,
                    at='2026-08-01T00:25:00Z')
                bu = two.unblock_card(
                    TENANT_A, b['card_id'], actor=ACTOR,
                    at='2026-08-01T00:25:00Z')
                self.assertEqual(au, bu)
                ac = one.cancel_card(
                    TENANT_A, a['card_id'], actor=ACTOR_B,
                    reason='Synthetic deterministic cancel',
                    at='2026-08-01T00:30:00Z')
                bc = two.cancel_card(
                    TENANT_A, b['card_id'], actor=ACTOR_B,
                    reason='Synthetic deterministic cancel',
                    at='2026-08-01T00:30:00Z')
                self.assertEqual(ac, bc)
                ar = one.card_utilisation(
                    TENANT_A, a['card_id'], month='2026-08',
                    at='2026-08-20T00:00:00Z')
                br = two.card_utilisation(
                    TENANT_A, b['card_id'], month='2026-08',
                    at='2026-08-20T00:00:00Z')
                self.assertEqual(ar, br)
                self.assertEqual(ar['status'], 'cancelled')
                self.assertEqual(ar['used_litres'], 250.0)
                self.assertEqual(ar['utilisation_percent'], 33.333333)
                self.assertEqual(one.list_utilisation(
                    TENANT_A, month='2026-08', at='2026-08-20T00:00:00Z'),
                    two.list_utilisation(
                        TENANT_A, month='2026-08', at='2026-08-20T00:00:00Z'))
                self.assertEqual(one.list_usage_postings(TENANT_A),
                                 two.list_usage_postings(TENANT_A))
                self.assertEqual(one.list_history(TENANT_A),
                                 two.list_history(TENANT_A))
                for record in (a, a2, ap, ab, au, ac, ar):
                    self.assertFalse(record['fuel_movement_performed'])
                    self.assertEqual(record['external_calls'], 0)
                    blob = json.dumps(record, allow_nan=False)
                    self.assertNotIn(SECRET_MARKER, blob)
                    self.assertNotIn(self.tmp.name, blob)
                    self.assertNotIn('4111111111111111', blob)
            with self.assertRaises(pfc.FuelCardStorageError):
                one.get_card(TENANT_A, a['card_id'])
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A370-NO-EXTERNAL-CALLS')

        # Card-id and posting-id collision exhaustion leave no partial rows.
        collision = pfc.PilotFuelCardRegistry(
            ':memory:', now=lambda: datetime(2026, 8, 15, tzinfo=UTC),
            id_generator=lambda prefix: prefix + 'a' * 24)
        self.addCleanup(collision.close)
        collision.create_card(
            TENANT_A, 'Collision Card One', assigned_driver_label='Driver A',
            assigned_vehicle_label='Vehicle A', monthly_cap_litres=100,
            actor=ACTOR)
        with self.assertRaises(pfc.FuelCardStorageError) as caught:
            collision.create_card(
                TENANT_A, 'Collision Card Two', assigned_driver_label='Driver B',
                assigned_vehicle_label='Vehicle B', monthly_cap_litres=100,
                actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Could not allocate fuel card id')
        self.assertEqual(len(collision.list_cards(TENANT_A)), 1)
        self.assertEqual(len(collision.list_history(TENANT_A)), 1)
        calls = [0]

        def posting_collision_generator(prefix):
            calls[0] += 1
            if calls[0] == 1:
                return 'fcd_' + 'b' * 24
            return 'fcu_' + 'a' * 24

        posting_collision = pfc.PilotFuelCardRegistry(
            ':memory:', now=lambda: datetime(2026, 8, 15, tzinfo=UTC),
            id_generator=posting_collision_generator)
        self.addCleanup(posting_collision.close)
        pc = posting_collision.create_card(
            TENANT_A, 'Posting Collision Card',
            assigned_driver_label='Driver PC', assigned_vehicle_label='Vehicle PC',
            monthly_cap_litres=100, actor=ACTOR)
        posting_collision.add_usage_posting(
            TENANT_A, pc['card_id'], litres=10, actor=ACTOR)
        with self.assertRaises(pfc.FuelCardStorageError) as caught:
            posting_collision.add_usage_posting(
                TENANT_A, pc['card_id'], litres=20, actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Could not allocate usage posting id')
        self.assertEqual(len(posting_collision.list_usage_postings(TENANT_A)), 1)
        self.assertEqual(
            [e['action'] for e in posting_collision.list_history(TENANT_A)],
            ['created', 'usage_posted'])

        # Constructor/clock/generator/path/closed and secret-free errors.
        for kwargs in ({'now': 'not-callable'},
                       {'id_generator': 'not-callable'}):
            with self.assertRaises(pfc.FuelCardValidationError):
                pfc.PilotFuelCardRegistry(':memory:', **kwargs)
        bad_clock = pfc.PilotFuelCardRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(pfc.FuelCardValidationError) as caught:
            bad_clock.create_card(
                TENANT_A, 'Bad Clock', assigned_driver_label='Driver',
                assigned_vehicle_label='Vehicle', monthly_cap_litres=100,
                actor=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (lambda prefix: 123,
                          lambda prefix: (_ for _ in ()).throw(
                              RuntimeError(SECRET_TEXT))):
            store = pfc.PilotFuelCardRegistry(':memory:', id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(pfc.FuelCardValidationError) as caught:
                store.create_card(
                    TENANT_A, 'Bad Generator', assigned_driver_label='Driver',
                    assigned_vehicle_label='Vehicle', monthly_cap_litres=100,
                    actor=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_posting_calls = [0]

        def bad_posting_generator(prefix):
            bad_posting_calls[0] += 1
            if bad_posting_calls[0] == 1:
                return 'fcd_' + 'd' * 24
            return 123

        bad_posting_store = pfc.PilotFuelCardRegistry(
            ':memory:', id_generator=bad_posting_generator)
        self.addCleanup(bad_posting_store.close)
        bad_generated_card = bad_posting_store.create_card(
            TENANT_A, 'Bad Posting Gen Card', assigned_driver_label='Driver',
            assigned_vehicle_label='Vehicle', monthly_cap_litres=100,
            actor=ACTOR)
        with self.assertRaises(pfc.FuelCardValidationError) as caught:
            bad_posting_store.add_usage_posting(
                TENANT_A, bad_generated_card['card_id'], litres=1,
                actor=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_path = Path(self.tmp.name) / 'directory-not-a-db'
        bad_path.mkdir()
        with self.assertRaises(pfc.FuelCardStorageError) as caught:
            pfc.PilotFuelCardRegistry(bad_path).close()
        self.assertEqual(str(caught.exception),
                         'Fuel card storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = pfc.PilotFuelCardRegistry(':memory:')
        closed.close()
        with self.assertRaises(pfc.FuelCardStorageError):
            closed.get_card(TENANT_A, raw['card_id'])
        with self.assertRaises(pfc.FuelCardStorageError):
            closed.list_cards(TENANT_A)
        with self.assertRaises(pfc.FuelCardStorageError):
            closed.add_usage_posting(
                TENANT_A, raw['card_id'], litres=1, actor=ACTOR)
        with self.assertRaises(pfc.FuelCardStorageError):
            closed.card_utilisation(TENANT_A, raw['card_id'])

        probe = reopened.get_card(TENANT_A, raw['card_id'])
        bad_calls = [
            lambda: reopened.create_card(
                TENANT_A, SECRET_TEXT, assigned_driver_label='Driver',
                assigned_vehicle_label='Vehicle', monthly_cap_litres=100,
                actor=ACTOR),
            lambda: reopened.create_card(
                TENANT_A, 'Error Card', assigned_driver_label=SECRET_TEXT,
                assigned_vehicle_label='Vehicle', monthly_cap_litres=100,
                actor=ACTOR),
            lambda: reopened.create_card(
                TENANT_A, 'Error Card', assigned_driver_label='Driver',
                assigned_vehicle_label=SECRET_TEXT, monthly_cap_litres=100,
                actor=ACTOR),
            lambda: reopened.create_card(
                TENANT_A, 'Error Card', assigned_driver_label='Driver',
                assigned_vehicle_label='Vehicle', monthly_cap_litres=SECRET_TEXT,
                actor=ACTOR),
            lambda: reopened.create_card(
                TENANT_A, 'Error Card', assigned_driver_label='Driver',
                assigned_vehicle_label='Vehicle', monthly_cap_litres=100,
                actor=SECRET_TEXT),
            lambda: reopened.create_card(
                TENANT_A, 'Error Card', assigned_driver_label='Driver',
                assigned_vehicle_label='Vehicle', monthly_cap_litres=100,
                actor=ACTOR, at=SECRET_TEXT),
            lambda: reopened.update_card(
                TENANT_A, probe['card_id'], actor=SECRET_TEXT,
                monthly_cap_litres=100),
            lambda: reopened.update_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                monthly_cap_litres=100, reason=SECRET_TEXT),
            lambda: reopened.update_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                card_label=SECRET_TEXT),
            lambda: reopened.update_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                assigned_driver_label=SECRET_TEXT),
            lambda: reopened.update_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                assigned_vehicle_label=SECRET_TEXT),
            lambda: reopened.update_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                monthly_cap_litres=SECRET_TEXT),
            lambda: reopened.update_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                monthly_cap_litres=100, at=SECRET_TEXT),
            lambda: reopened.block_card(
                TENANT_A, probe['card_id'], actor=SECRET_TEXT),
            lambda: reopened.block_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                reason=SECRET_TEXT),
            lambda: reopened.unblock_card(
                TENANT_A, probe['card_id'], actor=SECRET_TEXT),
            lambda: reopened.unblock_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                reason=SECRET_TEXT),
            lambda: reopened.cancel_card(
                TENANT_A, probe['card_id'], actor=SECRET_TEXT),
            lambda: reopened.cancel_card(
                TENANT_A, probe['card_id'], actor=ACTOR,
                reason=SECRET_TEXT),
            lambda: reopened.add_usage_posting(
                TENANT_A, probe['card_id'], litres=SECRET_TEXT, actor=ACTOR),
            lambda: reopened.add_usage_posting(
                TENANT_A, probe['card_id'], litres=1, actor=SECRET_TEXT),
            lambda: reopened.add_usage_posting(
                TENANT_A, probe['card_id'], litres=1, actor=ACTOR,
                posted_at=SECRET_TEXT),
            lambda: reopened.add_usage_posting(
                TENANT_A, probe['card_id'], litres=1, actor=ACTOR,
                at=SECRET_TEXT),
            lambda: reopened.card_utilisation(
                TENANT_A, probe['card_id'], month=SECRET_TEXT),
            lambda: reopened.card_utilisation(
                TENANT_A, probe['card_id'], at=SECRET_TEXT),
            lambda: reopened.list_utilisation(
                TENANT_A, month=SECRET_TEXT),
            lambda: reopened.list_utilisation(TENANT_A, at=SECRET_TEXT),
            lambda: reopened.list_usage_postings(
                TENANT_A, month=SECRET_TEXT),
            lambda: reopened.list_cards(
                TENANT_A, assigned_driver_label=SECRET_TEXT),
            lambda: reopened.list_cards(
                TENANT_A, assigned_vehicle_label=SECRET_TEXT),
            lambda: reopened.list_history(TENANT_A, action=SECRET_TEXT),
            lambda: reopened.get_card(TENANT_A, SECRET_TEXT),
            lambda: reopened.get_usage_posting(TENANT_A, SECRET_TEXT),
        ]
        for index, action in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(pfc.FuelCardValidationError) as caught:
                    action()
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertNotIn(self.tmp.name, str(caught.exception))
        self.assertEqual(pfc.CARD_STATUSES,
                         ('active', 'blocked', 'cancelled'))
        self.assertEqual(pfc.EVENT_ACTIONS, (
            'created', 'updated', 'blocked', 'unblocked', 'cancelled',
            'usage_posted'))


if __name__ == '__main__':
    unittest.main()
