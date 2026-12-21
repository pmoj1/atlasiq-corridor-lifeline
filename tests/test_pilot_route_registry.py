"""Synthetic tests for tenant-scoped pilot route registry backend (A360).

Temp private SQLite files/in-memory databases and injected deterministic clocks
only; no real tenant data, customer/site identities, secrets, coordinates,
network, email, provider or deployment calls. Proves:
- route creation validation of caller-supplied origin/destination labels,
  positive finite distance km/transit hours, optional alternate label, bounded
  secret-free actor/reason, aware timestamps/clock, unsupported extra fields,
  generated `route_<24hex>` ids, strict normalized tenant+origin+destination
  uniqueness/conflict, same-pair cross-tenant independence, append-only audit
  rows and SQLite protection triggers;
- full lifecycle active/suspended/retired including suspend/reactivate/retire,
  invalid/repeated/terminal transition errors with no mutation/audit, metadata
  partial updates on active/suspended routes (including clearing alternate
  label), no-op validation, uniqueness/destination warnings, retired update
  refusal and exact safe change/action audit history;
- strict tenant A/B isolation including same pair and same generated id across
  tenants, persistence over reopen, `:memory:`/context-manager/closed-store
  storage errors, explicit aware datetime/ISO/epoch normalization with raising
  clock, invalid/raising clocks, id generator validation/exhaustion, private
  0600/0700 permissions, list/history filters and strict bounded pagination,
  Unicode NFKC/casefold whitespace uniqueness, optional alternate labels,
  exact public fields with no customer/coordinate/computed-distance fields,
  and pure stdlib/SQLite AST import guard with no mapped-route/network/email
  hooks.
"""
import ast
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_route_registry as route_mod
from corridor_lifeline.pilot_route_registry import (
    ALLOWED_TRANSITIONS,
    DEFAULT_LIST_LIMIT,
    EVENT_ACTIONS,
    EVENTS_TABLE,
    LIFECYCLE_STATES,
    MAX_ACTOR_CHARS,
    MAX_DISTANCE_KM,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_REASON_CHARS,
    MAX_ROUTE_ID_LENGTH,
    MAX_TENANT_ID_LENGTH,
    MAX_TRANSIT_HOURS,
    ROUTE_ID_PATTERN,
    ROUTE_ID_PREFIX,
    ROUTES_TABLE,
    PilotRouteRegistry,
    PilotRouteRegistryStore,
    RouteConflictError,
    RouteNotFoundError,
    RouteRegistry,
    RouteRegistryError,
    RouteStateError,
    RouteStorageError,
    RouteValidationError,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
ROUTE_FIELDS = {
    'tenant_id', 'route_id', 'origin_site_label', 'destination_site_label',
    'distance_km', 'estimated_transit_hours', 'alternate_route_label',
    'status', 'is_active', 'is_suspended', 'is_retired', 'revision',
    'created_by', 'created_at', 'updated_by', 'updated_at', 'suspended_by',
    'suspended_at', 'reactivated_by', 'reactivated_at', 'retired_by',
    'retired_at', 'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'route_id', 'action', 'actor', 'at', 'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


def _conv(value):
    if type(value) in (int, float) and math.isfinite(value):
        return _dt(value)
    return value


class PilotRouteRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / 'pilot.sqlite3'
        self.clock = [T0]
        self.store = PilotRouteRegistry(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _create(self, tenant_id='ten_a', *, origin='Site Alpha',
                destination='Site Beta', distance=420.5, transit=6.25,
                alternate='North bypass', actor='planner@example.invalid',
                at=None, **extra):
        return self.store.create_route(
            tenant_id, origin_site_label=origin,
            destination_site_label=destination, distance_km=distance,
            estimated_transit_hours=transit,
            alternate_route_label=alternate, actor=actor, at=_conv(at),
            **extra)

    def test_create_route_validation_uniqueness_ids_audit_and_isolation(self):
        created = self._create()
        route_id = created['route_id']
        self.assertRegex(route_id, r'^route_[0-9a-f]{24}$')
        self.assertEqual(len(route_id), 30)
        self.assertEqual(created, {
            'tenant_id': 'ten_a',
            'route_id': route_id,
            'origin_site_label': 'Site Alpha',
            'destination_site_label': 'Site Beta',
            'distance_km': 420.5,
            'estimated_transit_hours': 6.25,
            'alternate_route_label': 'North bypass',
            'status': 'active',
            'is_active': True,
            'is_suspended': False,
            'is_retired': False,
            'revision': 1,
            'created_by': 'planner@example.invalid',
            'created_at': _iso(T0),
            'updated_by': 'planner@example.invalid',
            'updated_at': _iso(T0),
            'suspended_by': None,
            'suspended_at': None,
            'reactivated_by': None,
            'reactivated_at': None,
            'retired_by': None,
            'retired_at': None,
            'external_calls': 0,
        })
        self.assertEqual(set(created), ROUTE_FIELDS)
        history = self.store.list_history('ten_a')
        self.assertEqual(history, [{
            'event_id': 1,
            'tenant_id': 'ten_a',
            'route_id': route_id,
            'action': 'created',
            'actor': 'planner@example.invalid',
            'at': _iso(T0),
            'detail': {
                'origin_site_label': 'Site Alpha',
                'destination_site_label': 'Site Beta',
                'distance_km': 420.5,
                'estimated_transit_hours': 6.25,
                'alternate_route_label': 'North bypass',
                'status': 'active',
                'revision': 1,
            },
        }])
        self.assertEqual(set(history[0]), EVENT_FIELDS)
        self.assertEqual(self.store.get_route('ten_a', route_id), created)
        self.assertIsNone(self.store.get_route('ten_a', 'route_' + '0' * 24))
        self.assertIsNone(self.store.get_route('ten_other', route_id))
        self.assertEqual(self.store.list_routes('ten_other'), [])
        self.assertEqual(self.store.list_history('ten_other'), [])

        # Normalized case/whitespace duplicate pair conflicts without writes.
        with self.assertRaises(RouteConflictError) as caught:
            self._create(origin='  site   alpha  ', destination='SITE BETA')
        self.assertEqual(str(caught.exception),
                         'Route already exists for this origin and destination')
        self.assertEqual(len(self.store.list_routes('ten_a')), 1)
        self.assertEqual(len(self.store.list_history('ten_a')), 1)
        with self.assertRaises(RouteValidationError) as caught:
            self._create(origin='Site Alpha', destination=' site   alpha ')
        self.assertEqual(str(caught.exception),
                         'Origin and destination site labels must be different')
        self.assertEqual(len(self.store.list_routes('ten_a')), 1)

        # Swapped origin/destination is a distinct ordered pair.
        self.clock[0] = T0 + 10
        swapped = self._create(
            origin='Site Beta', destination='Site Alpha', distance=500.0,
            transit=8.0, alternate=None, actor=None, at=None)
        self.assertNotEqual(swapped['route_id'], route_id)
        self.assertEqual(swapped['created_by'], 'system')
        self.assertEqual(swapped['created_at'], _iso(T0 + 10))
        self.assertIsNone(swapped['alternate_route_label'])
        self.assertEqual(swapped['distance_km'], 500.0)
        self.assertEqual(swapped['estimated_transit_hours'], 8.0)
        self.assertEqual(swapped['status'], 'active')
        self.assertIs(swapped['is_active'], True)

        # Same pair in another tenant is independent with its own record/history.
        other_tenant = self._create(
            'ten_b', origin='Site Alpha', destination='Site Beta',
            distance=99.25, transit=1.5, alternate='Other tenant alternate',
            actor='other-planner@example.invalid', at=T0 + 15)
        self.assertEqual(other_tenant['tenant_id'], 'ten_b')
        self.assertEqual(other_tenant['distance_km'], 99.25)
        self.assertEqual(other_tenant['estimated_transit_hours'], 1.5)
        self.assertEqual(len(self.store.list_routes('ten_b')), 1)
        self.assertEqual(len(self.store.list_history('ten_b')), 1)
        self.assertEqual(self.store.get_route('ten_a', route_id), created)
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes('ten_a')],
            [swapped['route_id'], route_id])
        self.assertEqual(
            [row['action'] for row in self.store.list_history('ten_a')],
            ['created', 'created'])
        self.assertTrue(all(row['tenant_id'] == 'ten_a'
                            for row in self.store.list_history('ten_a')))
        self.assertTrue(all(row['tenant_id'] == 'ten_b'
                            for row in self.store.list_history('ten_b')))

        # Same origin/destination pair conflicts even after later lifecycle.
        self.store.suspend_route('ten_b', other_tenant['route_id'],
                                 actor='other-ops', at=T0 + 20)
        with self.assertRaises(RouteConflictError):
            self._create(
                'ten_b', origin='site alpha', destination='SITE BETA',
                distance=10, transit=1, alternate=None, actor='x')
        self.assertEqual(len(self.store.list_routes('ten_b')), 1)

        # Validation/secret-like rejection: fixed errors, no writes/echo/raw leak.
        secret_marker = 'SYNTHETIC-A360-ROUTE-SECRET-MARKER-4e7a'
        bad_kwargs = [
            {'origin': None}, {'origin': ''}, {'origin': '   '},
            {'origin': 'x' * (MAX_LABEL_CHARS + 1)},
            {'origin': 'bad\nlabel'}, {'origin': 'bad\x7flabel'},
            {'origin': 12}, {'origin': True},
            {'origin': f'password={secret_marker}'},
            {'origin': f'token={secret_marker}'},
            {'destination': None}, {'destination': ''},
            {'destination': '   '},
            {'destination': 'x' * (MAX_LABEL_CHARS + 1)},
            {'destination': 'bad\nlabel'}, {'destination': 'bad\x7flabel'},
            {'destination': 12}, {'destination': False},
            {'destination': f'password={secret_marker}'},
            {'destination': f'Bearer {secret_marker}'},
            {'alternate': ''}, {'alternate': '   '},
            {'alternate': 'x' * (MAX_LABEL_CHARS + 1)},
            {'alternate': 'bad\nlabel'}, {'alternate': 12},
            {'alternate': f'password={secret_marker}'},
            {'distance': None}, {'distance': '10'}, {'distance': True},
            {'distance': 0}, {'distance': -1}, {'distance': float('nan')},
            {'distance': float('inf')}, {'distance': MAX_DISTANCE_KM + 1},
            {'distance': 10**500}, {'distance': f'token={secret_marker}'},
            {'transit': None}, {'transit': '1'}, {'transit': False},
            {'transit': 0}, {'transit': -2}, {'transit': float('nan')},
            {'transit': float('inf')}, {'transit': MAX_TRANSIT_HOURS + 1},
            {'transit': 10**500}, {'transit': f'token={secret_marker}'},
            {'actor': ''}, {'actor': '   '}, {'actor': 'x' * 255},
            {'actor': 'bad\nactor'}, {'actor': 'bad\x7factor'},
            {'actor': 12}, {'actor': f'token={secret_marker}'},
            {'actor': f'password={secret_marker}'},
            {'actor': f'Bearer {secret_marker}'},
            {'actor': f'api_key={secret_marker}'},
            {'actor': f'atlasiq_pilot_session={secret_marker}'},
            {'at': datetime(2026, 1, 1)},
            {'at': '2026-01-01T00:00:00'}, {'at': 'bad-time'},
            {'at': True}, {'at': float('nan')}, {'at': float('inf')},
            {'at': object()},
        ]
        for bad in bad_kwargs:
            with self.subTest(bad=str(bad)[:90]):
                kwargs = {
                    'origin': 'Origin Bad', 'destination': 'Destination Bad',
                    'distance': 10, 'transit': 1, 'alternate': None,
                    'actor': 'planner@example.invalid', 'at': T0,
                }
                kwargs.update(bad)
                with self.assertRaises(RouteValidationError) as caught:
                    self._create('ten_bad', **kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        for bad_tenant in ('', None, ' ten', 'ten ', 'bad id', 'bad\nid',
                           'bad\tid', 'x' * 201, 12,
                           f'token={secret_marker}'):
            with self.assertRaises(RouteValidationError) as caught:
                self._create(bad_tenant)
            self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(RouteValidationError) as caught:
            self._create('ten_bad', **{f'password_{secret_marker}': 1})
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertNotIn(secret_marker, str(caught.exception))
        for bad_route_id in ('', 'route_bad', 'route_' + 'g' * 24,
                             'route_' + 'a' * 23, ' ' + route_id,
                             route_id + ' ', 12, None):
            with self.assertRaises(RouteValidationError) as caught:
                self.store.get_route('ten_a', bad_route_id)
            self.assertEqual(str(caught.exception), 'route_id is invalid')
        with self.assertRaises(RouteValidationError):
            self.store.get_route('', route_id)
        with self.assertRaises(RouteValidationError):
            self.store.get_route('ten_a', None)
        with self.assertRaises(RouteValidationError):
            self.store.list_history('ten_a', route_id='bad id')
        self.assertEqual(self.store.list_routes('ten_bad'), [])
        self.assertEqual(self.store.list_history('ten_bad'), [])
        self.assertIsNone(self.store.get_route(
            'ten_bad', 'route_' + '0' * 24))
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

        # SQLite protection triggers: retained routes, immutable fields,
        # append-only events, invalid direct lifecycle updates.
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {EVENTS_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(f'DELETE FROM {EVENTS_TABLE} WHERE event_id=1')
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'DELETE FROM {ROUTES_TABLE} WHERE route_id=?', (route_id,))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {ROUTES_TABLE} SET created_at=? WHERE route_id=?',
                    (_iso(T0 + 999), route_id))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {ROUTES_TABLE} SET status=? WHERE route_id=?',
                    ('retired', route_id))
            self.assertEqual(
                connection.execute(
                    f'SELECT actor FROM {EVENTS_TABLE} WHERE event_id=1'
                ).fetchone()[0], 'planner@example.invalid')
        finally:
            connection.close()
        self.assertEqual(self.store.get_route('ten_a', route_id), created)

    def test_lifecycle_suspend_reactivate_retire_update_history_and_terminal(self):
        route = self._create(
            origin='Site Alpha', destination='Site Beta', distance=420.5,
            transit=6.25, alternate='North bypass', actor='creator')
        rid = route['route_id']

        # suspend active -> suspended
        suspended = self.store.suspend_route(
            'ten_a', rid, actor='suspender@example.invalid',
            reason='  Road closure synthetic  ', at=_dt(T0 + 10))
        self.assertEqual(suspended['status'], 'suspended')
        self.assertIs(suspended['is_active'], False)
        self.assertIs(suspended['is_suspended'], True)
        self.assertIs(suspended['is_retired'], False)
        self.assertEqual(suspended['revision'], 2)
        self.assertEqual(suspended['updated_by'], 'suspender@example.invalid')
        self.assertEqual(suspended['updated_at'], _iso(T0 + 10))
        self.assertEqual(suspended['suspended_by'], 'suspender@example.invalid')
        self.assertEqual(suspended['suspended_at'], _iso(T0 + 10))
        self.assertIsNone(suspended['reactivated_by'])
        self.assertIsNone(suspended['retired_by'])
        self.assertEqual(suspended['distance_km'], 420.5)
        self.assertEqual(suspended['origin_site_label'], 'Site Alpha')
        state_suspended = self.store.get_route('ten_a', rid)
        events_suspended = self.store.list_history('ten_a', rid)
        self.assertEqual(len(events_suspended), 2)
        self.assertEqual(events_suspended[1], {
            'event_id': 2,
            'tenant_id': 'ten_a',
            'route_id': rid,
            'action': 'suspended',
            'actor': 'suspender@example.invalid',
            'at': _iso(T0 + 10),
            'detail': {
                'from_status': 'active',
                'to_status': 'suspended',
                'reason': 'Road closure synthetic',
                'revision': 2,
            },
        })
        with self.assertRaises(RouteStateError) as caught:
            self.store.suspend_route(
                'ten_a', rid, actor='again', reason='again', at=_dt(T0 + 11))
        self.assertEqual(str(caught.exception), 'Route is already suspended')
        self.assertEqual(self.store.get_route('ten_a', rid), state_suspended)
        self.assertEqual(self.store.list_history('ten_a', rid),
                         events_suspended)

        # Partial update while suspended is allowed and keeps suspended status.
        updated_suspended = self.store.update_route(
            'ten_a', rid, actor='updater@example.invalid',
            distance_km=430.75, reason='Corrected distance', at=T0 + 15)
        self.assertEqual(updated_suspended['status'], 'suspended')
        self.assertEqual(updated_suspended['revision'], 3)
        self.assertEqual(updated_suspended['distance_km'], 430.75)
        self.assertEqual(updated_suspended['origin_site_label'], 'Site Alpha')
        self.assertEqual(updated_suspended['destination_site_label'],
                         'Site Beta')
        self.assertEqual(updated_suspended['estimated_transit_hours'], 6.25)
        self.assertEqual(updated_suspended['alternate_route_label'],
                         'North bypass')
        self.assertEqual(updated_suspended['updated_by'],
                         'updater@example.invalid')
        self.assertEqual(updated_suspended['updated_at'], _iso(T0 + 15))
        self.assertEqual(updated_suspended['suspended_by'],
                         'suspender@example.invalid')
        self.assertEqual(updated_suspended['suspended_at'], _iso(T0 + 10))
        event_updated = self.store.list_history('ten_a', rid)[-1]
        self.assertEqual(event_updated['action'], 'updated')
        self.assertEqual(event_updated['detail'], {
            'changes': {
                'distance_km': {'from': 420.5, 'to': 430.75},
            },
            'reason': 'Corrected distance',
            'revision': 3,
        })

        # reactivate suspended -> active
        reactivated = self.store.reactivate_route(
            'ten_a', rid, actor='reactivator', reason=None, at=T0 + 20)
        self.assertEqual(reactivated['status'], 'active')
        self.assertIs(reactivated['is_active'], True)
        self.assertIs(reactivated['is_suspended'], False)
        self.assertEqual(reactivated['revision'], 4)
        self.assertEqual(reactivated['reactivated_by'], 'reactivator')
        self.assertEqual(reactivated['reactivated_at'], _iso(T0 + 20))
        self.assertEqual(reactivated['updated_by'], 'reactivator')
        self.assertEqual(reactivated['updated_at'], _iso(T0 + 20))
        self.assertEqual(reactivated['suspended_by'],
                         'suspender@example.invalid')
        self.assertEqual(reactivated['suspended_at'], _iso(T0 + 10))
        event_reactivated = self.store.list_history('ten_a', rid)[-1]
        self.assertEqual(event_reactivated['action'], 'reactivated')
        self.assertEqual(event_reactivated['detail'], {
            'from_status': 'suspended',
            'to_status': 'active',
            'reason': None,
            'revision': 4,
        })
        state_active = self.store.get_route('ten_a', rid)
        events_active = self.store.list_history('ten_a', rid)
        with self.assertRaises(RouteStateError) as caught:
            self.store.reactivate_route('ten_a', rid, actor='again')
        self.assertEqual(str(caught.exception), 'Route is already active')
        self.assertEqual(self.store.get_route('ten_a', rid), state_active)
        self.assertEqual(self.store.list_history('ten_a', rid), events_active)

        # suspend again then retire from suspended
        suspended_again = self.store.suspend_route(
            'ten_a', rid, actor='suspender-2', reason='Second hold',
            at=T0 + 25)
        self.assertEqual(suspended_again['status'], 'suspended')
        self.assertEqual(suspended_again['revision'], 5)
        self.assertEqual(suspended_again['suspended_by'], 'suspender-2')
        self.assertEqual(suspended_again['suspended_at'], _iso(T0 + 25))
        self.assertEqual(suspended_again['reactivated_by'], 'reactivator')
        self.assertEqual(suspended_again['reactivated_at'], _iso(T0 + 20))
        retired = self.store.retire_route(
            'ten_a', rid, actor='retirer', reason='Replaced by alternate',
            at=T0 + 30)
        self.assertEqual(retired['status'], 'retired')
        self.assertIs(retired['is_active'], False)
        self.assertIs(retired['is_suspended'], False)
        self.assertIs(retired['is_retired'], True)
        self.assertEqual(retired['revision'], 6)
        self.assertEqual(retired['retired_by'], 'retirer')
        self.assertEqual(retired['retired_at'], _iso(T0 + 30))
        self.assertEqual(retired['updated_by'], 'retirer')
        self.assertEqual(retired['updated_at'], _iso(T0 + 30))
        self.assertEqual(retired['suspended_by'], 'suspender-2')
        self.assertEqual(retired['suspended_at'], _iso(T0 + 25))
        event_retired = self.store.list_history('ten_a', rid)[-1]
        self.assertEqual(event_retired['action'], 'retired')
        self.assertEqual(event_retired['detail'], {
            'from_status': 'suspended',
            'to_status': 'retired',
            'reason': 'Replaced by alternate',
            'revision': 6,
        })
        self.assertEqual(
            [row['action'] for row in self.store.list_history('ten_a', rid)],
            ['created', 'suspended', 'updated', 'reactivated', 'suspended',
             'retired'])

        # Retired route is terminal; every repeat/invalid action/update fails
        # without mutation or new events.
        state_retired = self.store.get_route('ten_a', rid)
        events_retired = self.store.list_history('ten_a', rid)
        for operation, message in (
                (lambda: self.store.retire_route(
                    'ten_a', rid, actor='again', reason='again'), 'Route is already retired'),
                (lambda: self.store.suspend_route(
                    'ten_a', rid, actor='again', reason='again'),
                 'Retired route cannot be suspended'),
                (lambda: self.store.reactivate_route(
                    'ten_a', rid, actor='again', reason='again'),
                 'Retired route cannot be reactivated'),
                (lambda: self.store.update_route(
                    'ten_a', rid, actor='again', distance_km=1,
                    reason='no'), 'Retired route cannot be updated')):
            with self.assertRaises(RouteStateError) as caught:
                operation()
            self.assertEqual(str(caught.exception), message)
            self.assertEqual(self.store.get_route('ten_a', rid),
                             state_retired)
            self.assertEqual(self.store.list_history('ten_a', rid),
                             events_retired)

        # Second route: direct active -> retired allowed; terminal thereafter.
        route_two = self._create(
            origin='Site Gamma', destination='Site Delta', distance=50,
            transit=1.5, alternate=None, actor='creator-2', at=T0 + 35)
        retired_two = self.store.retire_route(
            'ten_a', route_two['route_id'], actor=None,
            reason='No longer used', at=T0 + 40)
        self.assertEqual(retired_two['status'], 'retired')
        self.assertEqual(retired_two['retired_by'], 'system')
        self.assertEqual(retired_two['retired_at'], _iso(T0 + 40))
        self.assertEqual(retired_two['revision'], 2)
        self.assertEqual(
            self.store.list_history('ten_a', route_two['route_id'])[-1]
            ['detail'],
            {'from_status': 'active', 'to_status': 'retired',
             'reason': 'No longer used', 'revision': 2})
        with self.assertRaises(RouteStateError):
            self.store.reactivate_route(
                'ten_a', route_two['route_id'], actor='x', reason='x')

        # Third route: full metadata update incl clearing alternate label.
        route_three = self._create(
            'ten_c', origin='Origin Three', destination='Destination Three',
            distance=100, transit=2.5, alternate='Alt Three',
            actor='creator-3', at=T0 + 45)
        rid_three = route_three['route_id']
        updated_three = self.store.update_route(
            'ten_c', rid_three, actor='editor',
            origin_site_label='  Origin Three New  ',
            destination_site_label='Destination Three New',
            distance_km=111.125, estimated_transit_hours=3.75,
            alternate_route_label=None, reason='Survey correction', at=T0 + 50)
        self.assertEqual(updated_three['origin_site_label'],
                         'Origin Three New')
        self.assertEqual(updated_three['destination_site_label'],
                         'Destination Three New')
        self.assertEqual(updated_three['distance_km'], 111.125)
        self.assertEqual(updated_three['estimated_transit_hours'], 3.75)
        self.assertIsNone(updated_three['alternate_route_label'])
        self.assertEqual(updated_three['status'], 'active')
        self.assertEqual(updated_three['revision'], 2)
        self.assertEqual(updated_three['created_by'], 'creator-3')
        self.assertEqual(updated_three['created_at'], _iso(T0 + 45))
        self.assertEqual(updated_three['updated_by'], 'editor')
        self.assertEqual(updated_three['updated_at'], _iso(T0 + 50))
        event_three = self.store.list_history('ten_c', rid_three)[-1]
        self.assertEqual(event_three['detail'], {
            'changes': {
                'origin_site_label': {
                    'from': 'Origin Three', 'to': 'Origin Three New'},
                'destination_site_label': {
                    'from': 'Destination Three',
                    'to': 'Destination Three New'},
                'distance_km': {'from': 100.0, 'to': 111.125},
                'estimated_transit_hours': {'from': 2.5, 'to': 3.75},
                'alternate_route_label': {
                    'from': 'Alt Three', 'to': None},
            },
            'reason': 'Survey correction',
            'revision': 2,
        })

        # No-op updates, same destination, uniqueness conflict, missing/foreign,
        # invalid field/actor/reason/at and unsupported fields all fail cleanly.
        state_three = self.store.get_route('ten_c', rid_three)
        events_three = self.store.list_history('ten_c', rid_three)
        with self.assertRaises(RouteValidationError) as caught:
            self.store.update_route('ten_c', rid_three, actor='editor')
        self.assertEqual(str(caught.exception),
                         'At least one route field must change')
        with self.assertRaises(RouteValidationError) as caught:
            self.store.update_route(
                'ten_c', rid_three, actor='editor',
                origin_site_label='Origin Three New')
        self.assertEqual(str(caught.exception),
                         'At least one route field must change')
        with self.assertRaises(RouteValidationError) as caught:
            self.store.update_route(
                'ten_c', rid_three, actor='editor',
                origin_site_label='destination   three new')
        self.assertEqual(str(caught.exception),
                         'Origin and destination site labels must be different')
        other_route = self._create(
            'ten_c', origin='Unique Origin', destination='Unique Destination',
            distance=10, transit=1, alternate=None, actor='creator-4',
            at=T0 + 55)
        with self.assertRaises(RouteConflictError) as caught:
            self.store.update_route(
                'ten_c', rid_three, actor='editor',
                origin_site_label='Unique Origin',
                destination_site_label='Unique Destination', at=T0 + 60)
        self.assertEqual(str(caught.exception),
                         'Route already exists for this origin and destination')
        self.assertEqual(self.store.get_route('ten_c', rid_three), state_three)
        self.assertEqual(self.store.list_history('ten_c', rid_three),
                         events_three)
        self.assertEqual(self.store.get_route('ten_c', other_route['route_id']),
                         other_route)
        for operation in (
                lambda: self.store.update_route(
                    'ten_other', rid_three, actor='x', distance_km=1),
                lambda: self.store.update_route(
                    'ten_c', 'route_' + 'f' * 24, actor='x', distance_km=1),
                lambda: self.store.suspend_route(
                    'ten_c', 'route_' + 'f' * 24, actor='x'),
                lambda: self.store.reactivate_route(
                    'ten_c', 'route_' + 'f' * 24, actor='x'),
                lambda: self.store.retire_route(
                    'ten_c', 'route_' + 'f' * 24, actor='x')):
            with self.assertRaises(RouteNotFoundError) as caught:
                operation()
            self.assertEqual(str(caught.exception), 'Route not found')
        secret_marker = 'SYNTHETIC-A360-UPDATE-SECRET-MARKER-8b3c'
        bad_updates = [
            {'origin_site_label': ''},
            {'origin_site_label': f'password={secret_marker}'},
            {'destination_site_label': f'token={secret_marker}'},
            {'distance_km': 0}, {'distance_km': float('nan')},
            {'distance_km': True}, {'distance_km': MAX_DISTANCE_KM + 1},
            {'estimated_transit_hours': -1},
            {'estimated_transit_hours': float('inf')},
            {'alternate_route_label': '   '},
            {'alternate_route_label': f'password={secret_marker}'},
            {'actor': f'token={secret_marker}'},
            {'reason': f'password={secret_marker}'},
            {'at': datetime(2026, 1, 1)}, {'at': 'bad-time'},
            {'at': float('nan')},
        ]
        for bad in bad_updates:
            kwargs = {'actor': 'editor', 'distance_km': 120}
            kwargs.update(bad)
            with self.subTest(bad=str(bad)[:80]):
                with self.assertRaises(RouteValidationError) as caught:
                    self.store.update_route('ten_c', rid_three, **kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(RouteValidationError) as caught:
            self.store.update_route(
                'ten_c', rid_three, actor='editor',
                **{'unexpected_field': 'spoof'})
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        for bad in ({'unexpected_field': 'spoof'}, {'route_id_extra': 'spoof'}):
            with self.assertRaises(RouteValidationError) as caught:
                self.store.suspend_route('ten_c', rid_three, **bad)
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
        self.assertEqual(self.store.get_route('ten_c', rid_three), state_three)
        self.assertEqual(self.store.list_history('ten_c', rid_three),
                         events_three)
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_tenant_isolation_clock_persistence_memory_privacy_and_pure_imports(self):
        # Tenant A/B same labels pair independent; foreign mutations generic
        # not-found and no cross-tenant history/state changes.
        route_a = self._create(
            'ten_a', origin='Shared Origin', destination='Shared Destination',
            distance=111, transit=2.5, alternate='A alt', actor='a-actor')
        route_b = self._create(
            'ten_b', origin='Shared Origin', destination='Shared Destination',
            distance=222, transit=5.5, alternate='B alt', actor='b-actor')
        self.assertEqual(route_a['tenant_id'], 'ten_a')
        self.assertEqual(route_b['tenant_id'], 'ten_b')
        self.assertEqual(self.store.get_route('ten_c', route_a['route_id']),
                         None)
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes('ten_a')],
            [route_a['route_id']])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes('ten_b')],
            [route_b['route_id']])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_history('ten_a')],
            [route_a['route_id']])
        self.assertTrue(all(row['tenant_id'] == 'ten_a'
                            for row in self.store.list_history('ten_a')))
        events_b = self.store.list_history('ten_b')
        for operation in (
                lambda: self.store.update_route(
                    'ten_b', route_a['route_id'], actor='x', distance_km=1),
                lambda: self.store.suspend_route(
                    'ten_b', route_a['route_id'], actor='x'),
                lambda: self.store.reactivate_route(
                    'ten_b', route_a['route_id'], actor='x'),
                lambda: self.store.retire_route(
                    'ten_b', route_a['route_id'], actor='x')):
            with self.assertRaises(RouteNotFoundError) as caught:
                operation()
            self.assertEqual(str(caught.exception), 'Route not found')
        self.assertEqual(self.store.get_route('ten_a', route_a['route_id']),
                         route_a)
        self.assertEqual(self.store.list_history('ten_b'), events_b)

        # Same generated route id may exist independently per tenant; a second
        # route in one tenant exhausts the deterministic generator cleanly.
        constant_generator = lambda prefix: prefix + 'a' * 24
        id_store = PilotRouteRegistry(
            self.root / 'same-id.sqlite3', now=lambda: T0,
            id_generator=constant_generator)
        self.addCleanup(id_store.close)
        same_a = id_store.create_route(
            'ten_a', origin_site_label='O', destination_site_label='D',
            distance_km=1, estimated_transit_hours=1, at=T0)
        same_b = id_store.create_route(
            'ten_b', origin_site_label='O', destination_site_label='D',
            distance_km=2, estimated_transit_hours=2, at=T0)
        self.assertEqual(same_a['route_id'], 'route_' + 'a' * 24)
        self.assertEqual(same_a['route_id'], same_b['route_id'])
        self.assertEqual(id_store.get_route('ten_a', same_a['route_id'])
                         ['distance_km'], 1.0)
        self.assertEqual(id_store.get_route('ten_b', same_b['route_id'])
                         ['distance_km'], 2.0)
        before_count = len(id_store.list_routes('ten_a'))
        before_events = len(id_store.list_history('ten_a'))
        with self.assertRaises(RouteStorageError) as caught:
            id_store.create_route(
                'ten_a', origin_site_label='Other O',
                destination_site_label='Other D', distance_km=3,
                estimated_transit_hours=3, at=T0)
        self.assertEqual(str(caught.exception), 'Could not allocate route id')
        self.assertEqual(len(id_store.list_routes('ten_a')), before_count)
        self.assertEqual(len(id_store.list_history('ten_a')), before_events)

        # Explicit aware datetime/ISO/epoch timestamps work with raising clock.
        aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        expected = '2026-01-02T03:04:05.000000+00:00'
        self.assertEqual(_iso(aware.timestamp()), expected)

        def _boom():
            raise RuntimeError('clock boom')

        clock_store = PilotRouteRegistry(
            self.root / 'clock.sqlite3', now=_boom)
        self.addCleanup(clock_store.close)
        created_time = clock_store.create_route(
            'ten_times', origin_site_label='Time Origin',
            destination_site_label='Time Destination', distance_km=5,
            estimated_transit_hours=1, at=aware.timestamp())
        self.assertEqual(created_time['created_at'], expected)
        self.assertEqual(created_time['updated_at'], expected)
        tid = created_time['route_id']
        updated_time = clock_store.update_route(
            'ten_times', tid, actor='editor', distance_km=6,
            at='2026-01-02T03:04:05Z')
        self.assertEqual(updated_time['updated_at'], expected)
        suspended_time = clock_store.suspend_route(
            'ten_times', tid, actor='ops', reason='synthetic',
            at='2026-01-02T11:04:05+08:00')
        self.assertEqual(suspended_time['suspended_at'], expected)
        reactivated_time = clock_store.reactivate_route(
            'ten_times', tid, actor='ops', at=aware)
        self.assertEqual(reactivated_time['reactivated_at'], expected)
        retired_time = clock_store.retire_route(
            'ten_times', tid, actor='ops', at=aware)
        self.assertEqual(retired_time['retired_at'], expected)
        for operation in (
                lambda: clock_store.create_route(
                    'ten_times', origin_site_label='No Clock Origin',
                    destination_site_label='No Clock Destination',
                    distance_km=1, estimated_transit_hours=1),
                lambda: clock_store.update_route(
                    'ten_times', tid, actor='x', distance_km=7),
                lambda: clock_store.suspend_route(
                    'ten_times', tid, actor='x'),
                lambda: clock_store.reactivate_route(
                    'ten_times', tid, actor='x'),
                lambda: clock_store.retire_route(
                    'ten_times', tid, actor='x')):
            with self.assertRaises(RouteValidationError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Route registry clock is invalid')
        # Reads need no clock.
        self.assertEqual(clock_store.get_route('ten_times', tid),
                         retired_time)
        self.assertEqual(len(clock_store.list_routes('ten_times')), 1)
        self.assertEqual(len(clock_store.list_history('ten_times')), 5)
        bad_at_values = (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                         'bad-time', True, float('nan'), float('inf'),
                         object())
        for bad_at in bad_at_values:
            with self.assertRaises(RouteValidationError) as caught:
                clock_store.create_route(
                    'ten_times', origin_site_label='Bad At Origin',
                    destination_site_label='Bad At Destination',
                    distance_km=1, estimated_transit_hours=1, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            with self.assertRaises(RouteValidationError) as caught:
                clock_store.update_route(
                    'ten_times', tid, actor='x', distance_km=8, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
        self.assertEqual(len(clock_store.list_routes('ten_times')), 1)

        # Invalid post-construction clocks/id generators fail safely; explicit
        # at still works for data operations.
        bad_clocks = (
            lambda: datetime(2026, 1, 1),
            lambda: '2026-01-01T00:00:00',
            lambda: 'bad-time',
            lambda: float('nan'),
            lambda: float('inf'),
            lambda: True,
            lambda: object(),
            _boom,
        )
        for index, bad_clock in enumerate(bad_clocks):
            bad_store = PilotRouteRegistry(
                self.root / f'bad-clock-{index}.sqlite3', now=bad_clock)
            self.addCleanup(bad_store.close)
            with self.assertRaises(RouteValidationError) as caught:
                bad_store.create_route(
                    'ten_bad_clock', origin_site_label='Clock O',
                    destination_site_label='Clock D', distance_km=1,
                    estimated_transit_hours=1)
            self.assertEqual(str(caught.exception),
                             'Route registry clock is invalid')
            explicit = bad_store.create_route(
                'ten_bad_clock', origin_site_label='Clock O',
                destination_site_label='Clock D', distance_km=1,
                estimated_transit_hours=1, at=aware)
            self.assertEqual(explicit['created_at'], expected)
            self.assertEqual(
                bad_store.get_route('ten_bad_clock', explicit['route_id'])
                ['route_id'], explicit['route_id'])
        for bad_now in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotRouteRegistry(self.store_path, now=bad_now)
            self.assertEqual(str(caught.exception), 'now must be callable')
        for bad_generator in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotRouteRegistry(self.store_path,
                                   id_generator=bad_generator)
            self.assertEqual(str(caught.exception),
                             'id_generator must be callable')
        for bad_generator in (lambda prefix: 'bad-id',
                              lambda prefix: 123):
            gen_store = PilotRouteRegistry(
                self.root / 'bad-gen.sqlite3', now=lambda: T0,
                id_generator=bad_generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(RouteValidationError) as caught:
                gen_store.create_route(
                    'ten_gen', origin_site_label='Gen O',
                    destination_site_label='Gen D', distance_km=1,
                    estimated_transit_hours=1, at=T0)
            self.assertEqual(str(caught.exception),
                             'Route id generator is invalid')
            self.assertEqual(gen_store.list_routes('ten_gen'), [])
            self.assertEqual(gen_store.list_history('ten_gen'), [])

        # Persistence over reopen, audit/idempotence, privacy, SQLite triggers.
        route_persist = self._create(
            'ten_persist', origin='Persist Origin',
            destination='Persist Destination', distance=12.5, transit=0.75,
            alternate='Persist Alt', actor='persist-actor', at=T0)
        self.store.update_route(
            'ten_persist', route_persist['route_id'], actor='persist-editor',
            distance_km=13.5, reason='Persist update', at=T0 + 5)
        self.store.suspend_route(
            'ten_persist', route_persist['route_id'], actor='persist-ops',
            reason='Persist suspend', at=T0 + 10)
        before_close_record = self.store.get_route(
            'ten_persist', route_persist['route_id'])
        before_close_history = self.store.list_history('ten_persist')
        self.assertEqual(stat.S_IMODE(os.stat(self.store_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        self.store.close()
        self.store.close()  # idempotent
        reopened = PilotRouteRegistry(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(
            reopened.get_route('ten_persist', route_persist['route_id']),
            before_close_record)
        self.assertEqual(reopened.list_history('ten_persist'),
                         before_close_history)
        self.assertEqual(len(reopened.list_routes('ten_a')), 1)
        self.assertEqual(len(reopened.list_routes('ten_b')), 1)
        with self.assertRaises(RouteConflictError):
            reopened.create_route(
                'ten_persist', origin_site_label='persist origin',
                destination_site_label='PERSIST destination',
                distance_km=1, estimated_transit_hours=1, at=T0 + 20)
        reactivated_after = reopened.reactivate_route(
            'ten_persist', route_persist['route_id'], actor='persist-ops',
            at=T0 + 25)
        self.assertEqual(reactivated_after['status'], 'active')
        self.assertEqual(reactivated_after['revision'], 4)
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {EVENTS_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'DELETE FROM {EVENTS_TABLE} WHERE event_id=1')
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'DELETE FROM {ROUTES_TABLE} WHERE route_id=?',
                    (route_persist['route_id'],))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {ROUTES_TABLE} SET status=? WHERE route_id=?',
                    ('retired', route_persist['route_id']))
        finally:
            connection.close()

        # :memory:, context manager, closed-store storage errors.
        memory = PilotRouteRegistry(':memory:', now=lambda: _dt(T0))
        self.addCleanup(memory.close)
        mem_route = memory.create_route(
            'ten_mem', origin_site_label='Mem Origin',
            destination_site_label='Mem Destination', distance_km=3,
            estimated_transit_hours=0.5, alternate_route_label=None,
            actor='mem-actor')
        self.assertEqual(mem_route['created_at'], _iso(T0))
        self.assertIsNone(mem_route['alternate_route_label'])
        self.assertEqual(memory.list_routes('ten_mem'), [mem_route])
        self.assertEqual(len(memory.list_history('ten_mem')), 1)
        with PilotRouteRegistry(':memory:', now=lambda: T0) as scoped:
            scoped.create_route(
                'ten_scoped', origin_site_label='Scoped O',
                destination_site_label='Scoped D', distance_km=1,
                estimated_transit_hours=1)
        with self.assertRaises(RouteStorageError):
            scoped.get_route('ten_scoped', 'route_' + 'a' * 24)
        memory.close()
        valid_memory_id = mem_route['route_id']
        for operation in (
                lambda: memory.create_route(
                    'ten_mem', origin_site_label='Other O',
                    destination_site_label='Other D', distance_km=1,
                    estimated_transit_hours=1),
                lambda: memory.update_route(
                    'ten_mem', valid_memory_id, actor='x', distance_km=2),
                lambda: memory.suspend_route(
                    'ten_mem', valid_memory_id, actor='x'),
                lambda: memory.reactivate_route(
                    'ten_mem', valid_memory_id, actor='x'),
                lambda: memory.retire_route(
                    'ten_mem', valid_memory_id, actor='x'),
                lambda: memory.get_route('ten_mem', valid_memory_id),
                lambda: memory.list_routes('ten_mem'),
                lambda: memory.list_history('ten_mem'),
                lambda: memory.get_history('ten_mem', valid_memory_id)):
            with self.assertRaises(RouteStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Route registry storage unavailable')

        # Public constants/exports and pure stdlib/SQLite AST import guard.
        self.assertEqual(ROUTE_ID_PREFIX, 'route_')
        self.assertEqual(ROUTE_ID_PATTERN, r'^route_[0-9a-f]{24}$')
        self.assertEqual(LIFECYCLE_STATES, ('active', 'suspended', 'retired'))
        self.assertEqual(EVENT_ACTIONS, (
            'created', 'updated', 'suspended', 'reactivated', 'retired'))
        self.assertEqual(ALLOWED_TRANSITIONS, {
            'active': ('suspended', 'retired'),
            'suspended': ('active', 'retired'),
            'retired': (),
        })
        self.assertEqual((DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT,
                          MAX_LIST_OFFSET), (200, 500, 100000))
        self.assertIs(PilotRouteRegistryStore, PilotRouteRegistry)
        self.assertIs(RouteRegistry, PilotRouteRegistry)
        for name in ('RouteRegistryError', 'RouteValidationError',
                     'RouteNotFoundError', 'RouteConflictError',
                     'RouteStateError', 'RouteStorageError',
                     'PilotRouteRegistry', 'PilotRouteRegistryStore',
                     'RouteRegistry'):
            self.assertTrue(hasattr(route_mod, name), name)
        for constant in (MAX_TENANT_ID_LENGTH, MAX_ROUTE_ID_LENGTH,
                         MAX_LABEL_CHARS, MAX_ACTOR_CHARS, MAX_REASON_CHARS,
                         MAX_DISTANCE_KM, MAX_TRANSIT_HOURS):
            self.assertIsInstance(constant, (int, float))
        source = Path(route_mod.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
        })
        self.assertNotIn('mapped_route', imported)
        for forbidden in ('send', 'notify', 'deliver', 'smtp', 'webhook',
                          'request', 'email'):
            self.assertFalse(hasattr(route_mod, forbidden), forbidden)
        self.assertIsInstance(re.fullmatch(ROUTE_ID_PATTERN,
                                           'route_' + '0' * 24), re.Match)

    def test_alternate_unicode_filters_pagination_and_public_fields(self):
        # Unicode NFKC/casefold/whitespace uniqueness; swapped pair allowed.
        unicode_route = self._create(
            'ten_u', origin='Café Site', destination='Depot One', distance=12.345678,
            transit=0.75, alternate='  Overflow   Route  ',
            actor='unicode-actor', at=T0)
        self.assertEqual(unicode_route['origin_site_label'], 'Café Site')
        self.assertEqual(unicode_route['destination_site_label'], 'Depot One')
        self.assertEqual(unicode_route['distance_km'], 12.345678)
        self.assertEqual(unicode_route['estimated_transit_hours'], 0.75)
        self.assertEqual(unicode_route['alternate_route_label'],
                         'Overflow   Route')
        self.assertEqual(set(unicode_route), ROUTE_FIELDS)
        for forbidden_field in (
                'origin_latitude', 'origin_longitude', 'destination_latitude',
                'destination_longitude', 'computed_distance_km', 'email',
                'contact_email', 'customer_name', 'supplier_name',
                'distance_speed_kmh', 'coordinates'):
            self.assertNotIn(forbidden_field, unicode_route)
        with self.assertRaises(RouteConflictError):
            self._create(
                'ten_u', origin='Cafe\u0301 Site', destination='  depot   one ',
                distance=1, transit=1, alternate=None, actor='x', at=T0 + 1)
        reversed_route = self._create(
            'ten_u', origin='Depot One', destination='Café Site',
            distance=20, transit=1.25, alternate=None, actor='reverse-actor',
            at=T0 + 2)
        self.assertNotEqual(reversed_route['route_id'],
                            unicode_route['route_id'])
        self.assertIsNone(reversed_route['alternate_route_label'])

        # Multiple routes for filters and deterministic newest-first ordering.
        self.clock[0] = T0 + 10
        route_two = self._create(
            'ten_u', origin='North Yard', destination='South Yard',
            distance=100, transit=2, alternate='East Bypass', actor='b-actor')
        self.clock[0] = T0 + 20
        route_three = self._create(
            'ten_u', origin='North Yard', destination='West Yard',
            distance=150, transit=3, alternate='West Bypass', actor='c-actor')
        self.clock[0] = T0 + 30
        route_four = self._create(
            'ten_u', origin='East Yard', destination='South Yard',
            distance=200, transit=4, alternate=None, actor='d-actor')
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes('ten_u')],
            [route_four['route_id'], route_three['route_id'],
             route_two['route_id'], reversed_route['route_id'],
             unicode_route['route_id']])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes(
                'ten_u', origin_site_label='  north   yard ',
                destination_site_label='SOUTH yard')],
            [route_two['route_id']])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes(
                'ten_u', origin_site_label='North Yard')],
            [route_three['route_id'], route_two['route_id']])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes(
                'ten_u', destination_site_label='South Yard')],
            [route_four['route_id'], route_two['route_id']])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes(
                'ten_u', limit=1, offset=1)],
            [route_three['route_id']])
        self.assertEqual(
            self.store.list_routes('ten_u', offset=100),
            [])

        # Lifecycle filters.
        self.store.suspend_route(
            'ten_u', route_two['route_id'], actor='ops', reason='Synthetic hold',
            at=T0 + 35)
        self.store.retire_route(
            'ten_u', route_three['route_id'], actor='ops',
            reason='Synthetic retire', at=T0 + 40)
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes(
                'ten_u', status='active')],
            [route_four['route_id'], reversed_route['route_id'],
             unicode_route['route_id']])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes(
                'ten_u', status='suspended')], [route_two['route_id']])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_routes(
                'ten_u', status='retired')], [route_three['route_id']])
        self.assertEqual(
            self.store.list_routes(
                'ten_u', status='active', origin_site_label='North Yard'), [])

        # Validation of list/filter/pagination/status and history parameters.
        secret_marker = 'SYNTHETIC-A360-FILTER-SECRET-MARKER-9c4d'
        for status in ('decommissioned', '', 'Active', None):
            if status is None:
                continue
            with self.assertRaises(RouteValidationError) as caught:
                self.store.list_routes('ten_u', status=status)
            self.assertEqual(str(caught.exception),
                             'status must be one of: active, suspended, retired')
        for bad_label in (None, '', '   ', 'x' * 161, 'bad\nlabel', 12,
                          f'password={secret_marker}'):
            if bad_label is None:
                continue
            with self.assertRaises(RouteValidationError) as caught:
                self.store.list_routes(
                    'ten_u', origin_site_label=bad_label)
            self.assertNotIn(secret_marker, str(caught.exception))
            with self.assertRaises(RouteValidationError) as caught:
                self.store.list_routes(
                    'ten_u', destination_site_label=bad_label)
            self.assertNotIn(secret_marker, str(caught.exception))
        for bad_limit in (0, 501, True, '1', None, 1.5):
            with self.assertRaises(RouteValidationError) as caught:
                self.store.list_routes('ten_u', limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', None, 1.5):
            with self.assertRaises(RouteValidationError) as caught:
                self.store.list_routes('ten_u', offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
        for bad_tenant in ('', None, 'bad id', 'bad\nid', 'x' * 201, 12):
            with self.assertRaises(RouteValidationError):
                self.store.list_routes(bad_tenant)
            with self.assertRaises(RouteValidationError):
                self.store.list_history(bad_tenant)
        with self.assertRaises(RouteValidationError) as caught:
            self.store.list_history('ten_u', action='deleted')
        self.assertEqual(
            str(caught.exception),
            'action must be one of: created, updated, suspended, '
            'reactivated, retired')
        with self.assertRaises(RouteValidationError) as caught:
            self.store.list_history('ten_u', route_id='bad id')
        self.assertEqual(str(caught.exception), 'route_id is invalid')
        with self.assertRaises(RouteValidationError) as caught:
            self.store.list_history('ten_u', limit=0)
        self.assertEqual(str(caught.exception),
                         'limit must be an integer from 1 to 500')
        with self.assertRaises(RouteValidationError) as caught:
            self.store.list_history('ten_u', offset=100001)
        self.assertEqual(str(caught.exception),
                         'offset must be an integer from 0 to 100000')

        # History filters, aliases and chronological/paginated ordering.
        history_all = self.store.list_history('ten_u')
        self.assertEqual(self.store.list_events('ten_u'), history_all)
        self.assertEqual(self.store.list_audit('ten_u'), history_all)
        self.assertEqual(
            [row['action'] for row in history_all],
            ['created', 'created', 'created', 'created', 'created',
             'suspended', 'retired'])
        self.assertEqual(
            [row['event_id'] for row in history_all],
            [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(
            [row['action'] for row in self.store.list_history(
                'ten_u', action='suspended')], ['suspended'])
        self.assertEqual(
            [row['route_id'] for row in self.store.list_history(
                'ten_u', route_id=route_two['route_id'])],
            [route_two['route_id'], route_two['route_id']])
        self.assertEqual(
            [row['action'] for row in self.store.list_history(
                'ten_u', route_id=route_two['route_id'])],
            ['created', 'suspended'])
        self.assertEqual(
            [row['event_id'] for row in self.store.list_history(
                'ten_u', limit=2, offset=1)], [2, 3])
        self.assertEqual(
            self.store.get_history('ten_u', route_two['route_id']),
            self.store.list_history('ten_u', route_id=route_two['route_id']))
        self.assertEqual(
            self.store.list_history('ten_u', route_id='route_' + '0' * 24),
            [])
        self.assertEqual(self.store.list_history('ten_other'), [])
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())


if __name__ == '__main__':
    unittest.main()
