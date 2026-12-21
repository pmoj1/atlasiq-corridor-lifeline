"""Synthetic tests for tenant-scoped corridor disruption registry backend (A374).

Temp private SQLite files/in-memory databases and injected deterministic clocks
only; no real corridor/customer data, live road/weather feeds, secrets, network,
email, provider or deployment calls. Proves:
- creation validation of caller-supplied corridor/route label, arbitrary
  disruption type/severity/source labels (examples closure/flood/fire are only
  labels, never fetched or asserted as real), reported/effective times with
  injected clock, future-reported-time refusal, generated `disr_<24hex>` ids,
  fixed honesty fields (`caller_supplied_labels_only=True`, `external_calls=0`),
  append-only audit history and SQLite protection triggers;
- full lifecycle reported -> confirmed -> cleared / cancelled plus direct
  transitions from reported, revision/actor/timestamp metadata, exact fixed
  events, repeated/invalid/terminal state errors with no mutation/audit,
  explicit/default cleared_at validation and missing/foreign generic errors;
- active-as-at temporal semantics across reported/effective/cleared/cancelled
  states: cancelled never active, active start = max(reported_at,
  effective_at) inclusive, cleared half-open [start, cleared_at) historically
  active, exact boundaries, clock advance/override, route-filtered and
  status/active listing ordered newest-first, strict pagination/filter errors;
- strict tenant A/B isolation including same generated id via constant
  generator/exhaustion, persistence over reopen, `:memory:`/context-manager/
  closed-store storage errors, explicit aware datetime/ISO/epoch timestamps
  with raising clock, invalid/raising clocks/generators, private 0600/0700
  permissions, history aliases/filtering/validation, exact public fields with
  no contact/coordinate/customer/price/live-road/closure-claim fields, and a
  pure stdlib/SQLite AST import guard proving no road/weather/network/email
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

from corridor_lifeline import pilot_corridor_disruptions as disruption_mod
from corridor_lifeline.pilot_corridor_disruptions import (
    CALLER_LABELS_ONLY_NOTICE,
    DEFAULT_LIST_LIMIT,
    DISRUPTION_ID_PATTERN,
    DISRUPTION_ID_PREFIX,
    DISRUPTIONS_TABLE,
    EVENT_ACTIONS,
    EVENTS_TABLE,
    LIFECYCLE_STATUSES,
    MAX_ACTOR_CHARS,
    MAX_DISRUPTION_ID_LENGTH,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_TENANT_ID_LENGTH,
    CorridorDisruptionRegistry,
    DisruptionNotFoundError,
    DisruptionRegistry,
    DisruptionRegistryError,
    DisruptionStateError,
    DisruptionStorageError,
    DisruptionValidationError,
    PilotCorridorDisruptionRegistry,
    PilotCorridorDisruptionRegistryStore,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
PUBLIC_FIELDS = {
    'tenant_id', 'disruption_id', 'corridor_route_label',
    'disruption_type_label', 'severity_label', 'source_label', 'status',
    'is_reported', 'is_confirmed', 'is_cleared', 'is_cancelled',
    'is_active_as_of', 'reported_at', 'reported_by', 'effective_at',
    'confirmed_at', 'confirmed_by', 'cleared_at', 'cleared_by',
    'cancelled_at', 'cancelled_by', 'revision', 'updated_at', 'updated_by',
    'caller_supplied_labels_only', 'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'disruption_id', 'action', 'actor', 'at',
    'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


def _conv(value):
    if type(value) in (int, float) and math.isfinite(value):
        return _dt(value)
    return value


class PilotCorridorDisruptionRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / 'pilot.sqlite3'
        self.clock = [T0]
        self.store = PilotCorridorDisruptionRegistry(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _create(self, tenant_id='ten_a', *, route='Corridor North',
                dtype='closure', severity='High',
                source='Synthetic operator report', reported_at=None,
                effective_at=None, actor='reporter@example.invalid', at=None,
                **extra):
        return self.store.create_disruption(
            tenant_id, corridor_route_label=route,
            disruption_type_label=dtype, severity_label=severity,
            source_label=source, reported_at=_conv(reported_at),
            effective_at=_conv(effective_at), actor=actor, at=_conv(at),
            **extra)

    def test_create_validation_ids_history_and_isolation(self):
        created = self._create()
        disruption_id = created['disruption_id']
        self.assertRegex(disruption_id, r'^disr_[0-9a-f]{24}$')
        self.assertEqual(len(disruption_id), 29)
        self.assertEqual(created, {
            'tenant_id': 'ten_a',
            'disruption_id': disruption_id,
            'corridor_route_label': 'Corridor North',
            'disruption_type_label': 'closure',
            'severity_label': 'High',
            'source_label': 'Synthetic operator report',
            'status': 'reported',
            'is_reported': True,
            'is_confirmed': False,
            'is_cleared': False,
            'is_cancelled': False,
            'is_active_as_of': True,
            'reported_at': _iso(T0),
            'reported_by': 'reporter@example.invalid',
            'effective_at': None,
            'confirmed_at': None,
            'confirmed_by': None,
            'cleared_at': None,
            'cleared_by': None,
            'cancelled_at': None,
            'cancelled_by': None,
            'revision': 1,
            'updated_at': _iso(T0),
            'updated_by': 'reporter@example.invalid',
            'caller_supplied_labels_only': True,
            'external_calls': 0,
        })
        self.assertEqual(set(created), PUBLIC_FIELDS)
        history = self.store.list_history('ten_a')
        self.assertEqual(history, [{
            'event_id': 1,
            'tenant_id': 'ten_a',
            'disruption_id': disruption_id,
            'action': 'reported',
            'actor': 'reporter@example.invalid',
            'at': _iso(T0),
            'detail': {
                'corridor_route_label': 'Corridor North',
                'disruption_type_label': 'closure',
                'severity_label': 'High',
                'source_label': 'Synthetic operator report',
                'reported_at': _iso(T0),
                'effective_at': None,
                'status': 'reported',
                'revision': 1,
            },
        }])
        self.assertEqual(set(history[0]), EVENT_FIELDS)
        self.assertEqual(self.store.get_disruption(
            'ten_a', disruption_id), created)
        self.assertIsNone(self.store.get_disruption(
            'ten_a', 'disr_' + '0' * 24))
        self.assertIsNone(self.store.get_disruption('ten_other',
                                                    disruption_id))
        self.assertEqual(self.store.list_disruptions('ten_other'), [])
        self.assertEqual(self.store.list_history('ten_other'), [])

        # Examples closure/flood/fire are merely caller-supplied labels; labels
        # are trimmed, multiple disruptions per route/type allowed, actor default.
        self.clock[0] = T0 + 10
        flood = self._create(
            dtype='flood', severity='Moderate',
            source='Synthetic radio label', actor=None)
        fire = self._create(
            route='  Corridor   North  ', dtype='fire', severity='Low',
            source='Caller note label', actor='planner-2')
        second_closure = self._create(
            dtype='closure', severity='High',
            source='Synthetic operator report', actor='planner-3')
        self.assertEqual(flood['disruption_type_label'], 'flood')
        self.assertEqual(flood['created_at'] if 'created_at' in flood else
                         flood['updated_at'], _iso(T0 + 10))
        self.assertEqual(flood['reported_by'], 'system')
        self.assertEqual(fire['corridor_route_label'], 'Corridor   North')
        self.assertEqual(fire['disruption_type_label'], 'fire')
        self.assertEqual(second_closure['disruption_type_label'], 'closure')
        self.assertNotEqual(second_closure['disruption_id'], disruption_id)
        self.assertEqual(len(self.store.list_disruptions('ten_a')), 4)
        created_rows = [created, flood, fire, second_closure]
        self.assertEqual(
            [row['disruption_id'] for row in
             self.store.list_disruptions('ten_a')],
            [row['disruption_id'] for row in sorted(
                created_rows,
                key=lambda row: (row['reported_at'], row['disruption_id']),
                reverse=True)])
        # Past reported_at with future effective_at: stored, not active at now.
        future_effect = self._create(
            route='Corridor South', dtype='fire', reported_at=T0 - 3600,
            effective_at=T0 + 7200, actor='planner-4')
        self.assertEqual(future_effect['reported_at'], _iso(T0 - 3600))
        self.assertEqual(future_effect['effective_at'], _iso(T0 + 7200))
        self.assertEqual(future_effect['updated_at'], _iso(T0 + 10))
        self.assertEqual(future_effect['reported_by'], 'planner-4')
        self.assertIs(future_effect['is_active_as_of'], False)
        self.assertEqual(
            self.store.list_history(
                'ten_a', future_effect['disruption_id'])[0]['detail'],
            {
                'corridor_route_label': 'Corridor South',
                'disruption_type_label': 'fire',
                'severity_label': 'High',
                'source_label': 'Synthetic operator report',
                'reported_at': _iso(T0 - 3600),
                'effective_at': _iso(T0 + 7200),
                'status': 'reported',
                'revision': 1,
            })

        # Isolation: same labels/type/severity/source in another tenant
        # independent, own lists/history.
        other_tenant = self._create(
            'ten_b', route='Corridor North', dtype='closure', severity='High',
            source='Synthetic operator report', actor='other-planner',
            at=T0 + 20)
        self.assertEqual(other_tenant['tenant_id'], 'ten_b')
        self.assertNotEqual(other_tenant['disruption_id'], disruption_id)
        self.assertEqual(len(self.store.list_disruptions('ten_b')), 1)
        self.assertEqual(len(self.store.list_history('ten_b')), 1)
        self.assertEqual(
            [row['disruption_id'] for row in
             self.store.list_disruptions('ten_a')],
            [row['disruption_id'] for row in sorted(
                [created, flood, fire, second_closure, future_effect],
                key=lambda row: (row['reported_at'], row['disruption_id']),
                reverse=True)])
        self.assertTrue(all(row['tenant_id'] == 'ten_a'
                            for row in self.store.list_history('ten_a')))
        self.assertTrue(all(row['tenant_id'] == 'ten_b'
                            for row in self.store.list_history('ten_b')))

        # Validation/secret-like rejection: fixed errors, no writes/echo/raw leak.
        secret_marker = 'SYNTHETIC-A374-DISRUPTION-SECRET-MARKER-6c9a'
        bad_kwargs = [
            {'reported_at': _dt(T0 + 11)},  # future relative clock T0+10
            {'effective_at': None},
            {'route': None}, {'route': ''}, {'route': '   '},
            {'route': 'x' * (MAX_LABEL_CHARS + 1)},
            {'route': 'bad\nlabel'}, {'route': 'bad\x7flabel'},
            {'route': 12}, {'route': True},
            {'route': f'password={secret_marker}'},
            {'route': f'token={secret_marker}'},
            {'dtype': None}, {'dtype': ''}, {'dtype': '   '},
            {'dtype': 'x' * (MAX_LABEL_CHARS + 1)},
            {'dtype': 'bad\nlabel'}, {'dtype': 12},
            {'dtype': f'password={secret_marker}'},
            {'dtype': f'Bearer {secret_marker}'},
            {'severity': None}, {'severity': ''}, {'severity': '   '},
            {'severity': 'x' * (MAX_LABEL_CHARS + 1)},
            {'severity': 'bad\nseverity'}, {'severity': 12},
            {'severity': f'password={secret_marker}'},
            {'source': None}, {'source': ''}, {'source': '   '},
            {'source': 'x' * (MAX_LABEL_CHARS + 1)},
            {'source': 'bad\nsource'}, {'source': 12},
            {'source': f'password={secret_marker}'},
            {'source': f'Bearer {secret_marker}'},
            {'reported_at': None}, {'reported_at': ''},
            {'reported_at': '2026-01-01T00:00:00'},
            {'reported_at': 'bad-time'}, {'reported_at': True},
            {'reported_at': float('nan')}, {'reported_at': object()},
            {'effective_at': ''}, {'effective_at': '2026-01-01T00:00:00'},
            {'effective_at': 'bad-time'}, {'effective_at': True},
            {'effective_at': float('nan')}, {'effective_at': object()},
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
        # reported_at=None is valid (defaults clock), so exclude it from the
        # invalid list assertion via a dedicated skip.
        for bad in bad_kwargs:
            if bad == {'reported_at': None} or bad == {'effective_at': None}:
                continue
            with self.subTest(bad=str(bad)[:90]):
                kwargs = {
                    'route': 'Corridor Bad', 'dtype': 'closure',
                    'severity': 'High', 'source': 'Synthetic report',
                    'actor': 'planner@example.invalid', 'at': T0 + 10,
                }
                kwargs.update(bad)
                with self.assertRaises(DisruptionValidationError) as caught:
                    self._create('ten_bad', **kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        for bad_tenant in ('', None, ' ten', 'ten ', 'bad id', 'bad\nid',
                           'bad\tid', 'x' * 201, 12,
                           f'token={secret_marker}'):
            with self.assertRaises(DisruptionValidationError) as caught:
                self._create(bad_tenant, at=T0 + 10)
            self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(DisruptionValidationError) as caught:
            self._create('ten_bad', **{f'password_{secret_marker}': 1})
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertNotIn(secret_marker, str(caught.exception))
        # reported_at explicit now and reported_at past with explicit at work.
        self.assertEqual(self._create(
            'ten_ok', reported_at=T0 + 10, at=T0 + 10)['reported_at'],
            _iso(T0 + 10))
        past_ok = self._create(
            'ten_ok', reported_at=T0, at=T0 + 10)
        self.assertEqual(past_ok['reported_at'], _iso(T0))
        self.assertEqual(past_ok['updated_at'], _iso(T0 + 10))
        for bad_id in ('', 'disr_bad', 'disr_' + 'g' * 24,
                       'disr_' + 'a' * 23, ' ' + disruption_id,
                       disruption_id + ' ', 12, None):
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.get_disruption('ten_a', bad_id)
            self.assertEqual(str(caught.exception),
                             'disruption_id is invalid')
        with self.assertRaises(DisruptionValidationError):
            self.store.get_disruption('', disruption_id)
        with self.assertRaises(DisruptionValidationError):
            self.store.list_history('ten_a', disruption_id='bad id')
        self.assertEqual(self.store.list_disruptions('ten_bad'), [])
        self.assertEqual(self.store.list_history('ten_bad'), [])
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

        # SQLite retention/immutability/append-only/illegal update guards.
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
                    f'DELETE FROM {DISRUPTIONS_TABLE} WHERE disruption_id=?',
                    (disruption_id,))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {DISRUPTIONS_TABLE} SET corridor_route_label=? '
                    'WHERE disruption_id=?',
                    ('Tampered Route', disruption_id))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {DISRUPTIONS_TABLE} SET reported_at=? '
                    'WHERE disruption_id=?',
                    (_iso(T0 + 100), disruption_id))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {DISRUPTIONS_TABLE} SET status=?, revision=? '
                    'WHERE disruption_id=?',
                    ('reported', 2, disruption_id))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {DISRUPTIONS_TABLE} SET status=?, revision=? '
                    'WHERE disruption_id=?',
                    ('cleared', 2, disruption_id))
            self.assertEqual(
                connection.execute(
                    f'SELECT actor FROM {EVENTS_TABLE} WHERE event_id=1'
                ).fetchone()[0], 'reporter@example.invalid')
        finally:
            connection.close()
        self.assertEqual(self.store.get_disruption('ten_a', disruption_id),
                         created)

    def test_confirm_clear_cancel_lifecycle_history_and_terminal_errors(self):
        dossier = self._create(
            route='Corridor North', dtype='closure', severity='High',
            source='Synthetic operator report', reported_at=T0 - 7200,
            effective_at=T0 - 3600, actor='planner', at=T0)
        did = dossier['disruption_id']
        confirmed = self.store.confirm_disruption(
            'ten_a', did, actor='confirm-actor', at=T0 + 10)
        self.assertEqual(confirmed['status'], 'confirmed')
        self.assertIs(confirmed['is_reported'], False)
        self.assertIs(confirmed['is_confirmed'], True)
        self.assertIs(confirmed['is_cleared'], False)
        self.assertIs(confirmed['is_cancelled'], False)
        self.assertIs(confirmed['is_active_as_of'], True)
        self.assertEqual(confirmed['revision'], 2)
        self.assertEqual(confirmed['confirmed_at'], _iso(T0 + 10))
        self.assertEqual(confirmed['confirmed_by'], 'confirm-actor')
        self.assertEqual(confirmed['updated_at'], _iso(T0 + 10))
        self.assertEqual(confirmed['updated_by'], 'confirm-actor')
        self.assertEqual(confirmed['reported_at'], _iso(T0 - 7200))
        self.assertEqual(confirmed['reported_by'], 'planner')
        self.assertEqual(confirmed['effective_at'], _iso(T0 - 3600))
        self.assertIsNone(confirmed['cleared_at'])
        self.assertIsNone(confirmed['cancelled_at'])
        events_after_confirm = self.store.list_history('ten_a', did)
        self.assertEqual([row['action'] for row in events_after_confirm],
                         ['reported', 'confirmed'])
        self.assertEqual(events_after_confirm[1], {
            'event_id': events_after_confirm[1]['event_id'],
            'tenant_id': 'ten_a',
            'disruption_id': did,
            'action': 'confirmed',
            'actor': 'confirm-actor',
            'at': _iso(T0 + 10),
            'detail': {
                'confirmed_at': _iso(T0 + 10),
                'status': 'confirmed',
                'revision': 2,
            },
        })
        state_confirmed = self.store.get_disruption('ten_a', did)
        with self.assertRaises(DisruptionStateError) as caught:
            self.store.confirm_disruption(
                'ten_a', did, actor='again', at=T0 + 11)
        self.assertEqual(str(caught.exception),
                         'Disruption is already confirmed')
        self.assertEqual(self.store.get_disruption('ten_a', did),
                         state_confirmed)
        self.assertEqual(self.store.list_history('ten_a', did),
                         events_after_confirm)

        # Clear confirmed disruption with explicit historical cleared_at
        # (>= reported/effective and <= now): terminal, confirmed fields kept.
        cleared = self.store.clear_disruption(
            'ten_a', did, cleared_at=T0 - 100, actor='clear-actor',
            at=T0 + 20)
        self.assertEqual(cleared['status'], 'cleared')
        self.assertIs(cleared['is_cleared'], True)
        self.assertIs(cleared['is_active_as_of'], False)
        self.assertEqual(cleared['revision'], 3)
        self.assertEqual(cleared['cleared_at'], _iso(T0 - 100))
        self.assertEqual(cleared['cleared_by'], 'clear-actor')
        self.assertEqual(cleared['confirmed_at'], _iso(T0 + 10))
        self.assertEqual(cleared['confirmed_by'], 'confirm-actor')
        self.assertEqual(cleared['updated_at'], _iso(T0 + 20))
        self.assertEqual(cleared['updated_by'], 'clear-actor')
        events_cleared = self.store.list_history('ten_a', did)
        self.assertEqual([row['action'] for row in events_cleared],
                         ['reported', 'confirmed', 'cleared'])
        self.assertEqual(events_cleared[2]['detail'], {
            'cleared_at': _iso(T0 - 100),
            'status': 'cleared',
            'revision': 3,
        })
        state_cleared = self.store.get_disruption('ten_a', did)
        for operation, message in (
                (lambda: self.store.clear_disruption(
                    'ten_a', did, actor='x', at=T0 + 30),
                 'Disruption is already cleared'),
                (lambda: self.store.confirm_disruption(
                    'ten_a', did, actor='x', at=T0 + 30),
                 'Cleared disruption cannot be confirmed'),
                (lambda: self.store.cancel_disruption(
                    'ten_a', did, actor='x', at=T0 + 30),
                 'Cleared disruption cannot be cancelled')):
            with self.assertRaises(DisruptionStateError) as caught:
                operation()
            self.assertEqual(str(caught.exception), message)
            self.assertEqual(self.store.get_disruption('ten_a', did),
                             state_cleared)
            self.assertEqual(self.store.list_history('ten_a', did),
                             events_cleared)

        # Confirmed -> cancelled; cancelled terminal, confirmed fields kept.
        cancel_target = self._create(
            route='Corridor South', dtype='flood', severity='Moderate',
            source='Synthetic radio label', reported_at=T0 - 1000,
            actor='planner', at=T0)
        cid = cancel_target['disruption_id']
        self.store.confirm_disruption(
            'ten_a', cid, actor='confirm-2', at=T0 + 30)
        cancelled = self.store.cancel_disruption(
            'ten_a', cid, actor='cancel-actor', at=T0 + 40)
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertIs(cancelled['is_cancelled'], True)
        self.assertIs(cancelled['is_active_as_of'], False)
        self.assertEqual(cancelled['revision'], 3)
        self.assertEqual(cancelled['cancelled_at'], _iso(T0 + 40))
        self.assertEqual(cancelled['cancelled_by'], 'cancel-actor')
        self.assertEqual(cancelled['confirmed_at'], _iso(T0 + 30))
        self.assertEqual(cancelled['confirmed_by'], 'confirm-2')
        self.assertIsNone(cancelled['cleared_at'])
        self.assertEqual(cancelled['updated_at'], _iso(T0 + 40))
        events_cancelled = self.store.list_history('ten_a', cid)
        self.assertEqual([row['action'] for row in events_cancelled],
                         ['reported', 'confirmed', 'cancelled'])
        self.assertEqual(events_cancelled[2]['detail'], {
            'cancelled_at': _iso(T0 + 40),
            'status': 'cancelled',
            'revision': 3,
        })
        state_cancelled = self.store.get_disruption('ten_a', cid)
        for operation, message in (
                (lambda: self.store.cancel_disruption(
                    'ten_a', cid, actor='x', at=T0 + 50),
                 'Disruption is already cancelled'),
                (lambda: self.store.confirm_disruption(
                    'ten_a', cid, actor='x', at=T0 + 50),
                 'Cancelled disruption cannot be confirmed'),
                (lambda: self.store.clear_disruption(
                    'ten_a', cid, actor='x', at=T0 + 50),
                 'Cancelled disruption cannot be cleared')):
            with self.assertRaises(DisruptionStateError) as caught:
                operation()
            self.assertEqual(str(caught.exception), message)
            self.assertEqual(self.store.get_disruption('ten_a', cid),
                             state_cancelled)
            self.assertEqual(self.store.list_history('ten_a', cid),
                             events_cancelled)

        # Direct reported -> cancelled and reported -> cleared are allowed.
        direct_cancel = self._create(
            route='Corridor East', dtype='fire', actor='planner', at=T0)
        cancelled_direct = self.store.cancel_disruption(
            'ten_a', direct_cancel['disruption_id'], actor=None, at=T0 + 50)
        self.assertEqual(cancelled_direct['status'], 'cancelled')
        self.assertEqual(cancelled_direct['revision'], 2)
        self.assertEqual(cancelled_direct['cancelled_by'], 'system')
        self.assertEqual(cancelled_direct['cancelled_at'], _iso(T0 + 50))
        self.assertIsNone(cancelled_direct['confirmed_by'])

        direct_clear = self._create(
            route='Corridor East', dtype='flood',
            reported_at=T0 - 500, actor='planner', at=T0)
        c2 = direct_clear['disruption_id']
        # Clear validation errors leave the pending record untouched.
        state_pending = self.store.get_disruption('ten_a', c2)
        events_pending = self.store.list_history('ten_a', c2)
        for kwargs in (
                {'cleared_at': T0 + 1, 'at': T0},
                {'cleared_at': T0 - 501, 'at': T0},
                {'cleared_at': 'bad-time', 'at': T0},
                {'cleared_at': '2026-01-01T00:00:00', 'at': T0},
                {'cleared_at': True, 'at': T0},
                {'cleared_at': float('nan'), 'at': T0},
                {'cleared_at': None, 'at': 'bad-time'},
                {'cleared_at': None, 'at': datetime(2026, 1, 1)},
                {'cleared_at': None, 'actor': 'token=secret-marker'},
                {'cleared_at': None, 'at': T0, 'unexpected': 'x'}):
            with self.subTest(kwargs=str(kwargs)[:80]):
                with self.assertRaises(DisruptionValidationError):
                    self.store.clear_disruption(
                        'ten_a', c2, **kwargs)
        state_pending = self.store.get_disruption('ten_a', c2)
        with self.assertRaises(DisruptionValidationError) as caught:
            self.store.clear_disruption(
                'ten_a', c2, cleared_at=T0 + 1, at=T0)
        self.assertEqual(str(caught.exception),
                         'cleared_at cannot be after the current time')
        with self.assertRaises(DisruptionValidationError) as caught:
            self.store.clear_disruption(
                'ten_a', c2, cleared_at=T0 - 501, at=T0)
        self.assertEqual(str(caught.exception),
                         'cleared_at cannot be before reported/effective time')
        self.assertEqual(self.store.get_disruption('ten_a', c2),
                         state_pending)
        self.assertEqual(self.store.list_history('ten_a', c2), events_pending)
        cleared_direct = self.store.clear_disruption(
            'ten_a', c2, cleared_at=T0 - 400, actor='clear-2', at=T0 + 60)
        self.assertEqual(cleared_direct['status'], 'cleared')
        self.assertEqual(cleared_direct['revision'], 2)
        self.assertEqual(cleared_direct['cleared_at'], _iso(T0 - 400))
        self.assertEqual(cleared_direct['cleared_by'], 'clear-2')
        self.assertIsNone(cleared_direct['confirmed_at'])
        self.assertIsNone(cleared_direct['confirmed_by'])
        self.assertIs(cleared_direct['is_active_as_of'], False)

        # Default cleared_at uses transition instant; default actor system.
        default_clear = self._create(
            route='Corridor West', dtype='closure', actor='planner', at=T0)
        cleared_default = self.store.clear_disruption(
            'ten_a', default_clear['disruption_id'], cleared_at=None,
            actor=None, at=T0 + 100)
        self.assertEqual(cleared_default['cleared_at'], _iso(T0 + 100))
        self.assertEqual(cleared_default['cleared_by'], 'system')
        self.assertEqual(cleared_default['updated_at'], _iso(T0 + 100))
        self.assertEqual(cleared_default['revision'], 2)

        # Effective in future: clearing now (default or explicit) cannot precede
        # effective_at; once clock/ at passes effective a future cleared_at works.
        future_eff = self._create(
            route='Corridor West', dtype='fire', reported_at=T0 - 100,
            effective_at=T0 + 100, actor='planner', at=T0)
        with self.assertRaises(DisruptionValidationError) as caught:
            self.store.clear_disruption(
                'ten_a', future_eff['disruption_id'], at=T0)
        self.assertEqual(str(caught.exception),
                         'cleared_at cannot be before reported/effective time')
        self.assertEqual(self.store.get_disruption(
            'ten_a', future_eff['disruption_id'])['status'], 'reported')

        # Missing/foreign generic not-found and input validation on transitions.
        secret_marker = 'SYNTHETIC-A374-LIFECYCLE-SECRET-MARKER-2f7c'
        for tenant_id, target in (
                ('ten_a', 'disr_' + '0' * 24),
                ('ten_b', did),
                ('ten_x', did)):
            with self.assertRaises(DisruptionNotFoundError) as caught:
                self.store.confirm_disruption(tenant_id, target, at=T0 + 200)
            self.assertEqual(str(caught.exception), 'Disruption not found')
            with self.assertRaises(DisruptionNotFoundError):
                self.store.cancel_disruption(tenant_id, target, at=T0 + 200)
            with self.assertRaises(DisruptionNotFoundError):
                self.store.clear_disruption(tenant_id, target, at=T0 + 200)
        pending_id = future_eff['disruption_id']
        pending_state = self.store.get_disruption('ten_a', pending_id)
        pending_events = self.store.list_history('ten_a', pending_id)
        for operation, kwargs, marker_check in (
                (self.store.confirm_disruption,
                 {'actor': f'token={secret_marker}'}, True),
                (self.store.confirm_disruption, {'at': 'bad-time'}, False),
                (self.store.confirm_disruption,
                 {'unknown_field': 'x'}, False),
                (self.store.cancel_disruption,
                 {'actor': f'password={secret_marker}'}, True),
                (self.store.cancel_disruption,
                 {'at': datetime(2026, 1, 1)}, False),
                (self.store.clear_disruption,
                 {'actor': f'token={secret_marker}'}, True),
                (self.store.clear_disruption, {'at': 'bad-time'}, False),
                (self.store.clear_disruption,
                 {'cleared_at': f'password={secret_marker}'}, True),
                (self.store.clear_disruption,
                 {'cleared_at': None, 'unsupported': 'x'}, False)):
            with self.subTest(operation=str(operation), kwargs=str(kwargs)[:70]):
                with self.assertRaises(DisruptionValidationError) as caught:
                    operation('ten_a', pending_id, **kwargs)
                if marker_check:
                    self.assertNotIn(secret_marker, str(caught.exception))
        self.assertEqual(self.store.get_disruption('ten_a', pending_id),
                         pending_state)
        self.assertEqual(self.store.list_history('ten_a', pending_id),
                         pending_events)
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_active_as_of_temporal_boundaries_clock_route_filters_and_listing(self):
        active_past = self._create(
            route='Corridor North', dtype='flood', severity='Moderate',
            source='Synthetic report A', reported_at=T0 - 7200,
            effective_at=None, actor='planner', at=T0)
        future_effect = self._create(
            route='Corridor North', dtype='fire', severity='High',
            source='Synthetic report B', reported_at=T0 - 3600,
            effective_at=T0 + 3600, actor='planner', at=T0)
        retro_effective = self._create(
            route='Corridor South', dtype='closure', severity='High',
            source='Synthetic report C', reported_at=T0 - 1800,
            effective_at=T0 - 7200, actor='planner', at=T0)
        confirmation = self.store.confirm_disruption(
            'ten_a', retro_effective['disruption_id'], actor='confirm',
            at=T0 + 10)
        self.assertEqual(confirmation['status'], 'confirmed')
        cleared_record = self._create(
            route='Corridor West', dtype='closure', severity='High',
            source='Synthetic report D', reported_at=T0 - 10800,
            effective_at=T0 - 7200, actor='planner', at=T0)
        cleared = self.store.clear_disruption(
            'ten_a', cleared_record['disruption_id'], cleared_at=T0 - 3600,
            actor='clear', at=T0 + 20)
        self.assertEqual(cleared['status'], 'cleared')
        cancelled_record = self._create(
            route='Corridor West', dtype='fire', severity='Low',
            source='Synthetic report E', reported_at=T0 - 5000,
            effective_at=T0 - 5000, actor='planner', at=T0)
        cancelled = self.store.cancel_disruption(
            'ten_a', cancelled_record['disruption_id'], actor='cancel',
            at=T0 + 30)
        self.assertEqual(cancelled['status'], 'cancelled')
        unicode_route = self._create(
            route='Café Route', dtype='storm', severity='Moderate',
            source='Synthetic report F', reported_at=T0 - 1000,
            effective_at=None, actor='planner', at=T0)

        # Injected clock default active-as-at at T0: reported/confirmed active
        # from max(reported,effective), future-effective not yet, cleared/cancelled no.
        self.assertEqual(
            [row['disruption_id'] for row in
             self.store.active_as_of('ten_a')],
            [unicode_route['disruption_id'],
             retro_effective['disruption_id'],
             active_past['disruption_id']])
        self.assertEqual(
            [row['disruption_id'] for row in
             self.store.active_as_of('ten_a', T0)],
            [unicode_route['disruption_id'],
             retro_effective['disruption_id'],
             active_past['disruption_id']])
        for row in self.store.active_as_of('ten_a'):
            self.assertIs(row['is_active_as_of'], True)
        self.assertNotIn(future_effect['disruption_id'],
                         [row['disruption_id'] for row in
                          self.store.active_as_of('ten_a')])
        self.assertNotIn(cleared_record['disruption_id'],
                         [row['disruption_id'] for row in
                          self.store.active_as_of('ten_a')])
        self.assertNotIn(cancelled_record['disruption_id'],
                         [row['disruption_id'] for row in
                          self.store.active_as_of('ten_a')])

        # Boundary matrix for each temporal case.
        future_id = future_effect['disruption_id']
        for as_of, expected in (
                (T0 - 3601, False), (T0 - 3600, False), (T0, False),
                (T0 + 3599, False), (T0 + 3600, True), (T0 + 3601, True)):
            self.assertIs(self.store.get_disruption(
                'ten_a', future_id, as_of=_conv(as_of))
                ['is_active_as_of'], expected, as_of)
        retro_id = retro_effective['disruption_id']
        for as_of, expected in (
                (T0 - 7201, False), (T0 - 7200, False),
                (T0 - 1801, False), (T0 - 1800, True), (T0, True)):
            self.assertIs(self.store.get_disruption(
                'ten_a', retro_id, as_of=_conv(as_of))
                ['is_active_as_of'], expected, as_of)
        cleared_id = cleared_record['disruption_id']
        for as_of, expected in (
                (T0 - 10800, False), (T0 - 7201, False),
                (T0 - 7200, True), (T0 - 3601, True),
                (T0 - 3600, False), (T0, False)):
            self.assertIs(self.store.get_disruption(
                'ten_a', cleared_id, as_of=_conv(as_of))
                ['is_active_as_of'], expected, as_of)
        cancelled_id = cancelled_record['disruption_id']
        for as_of in (T0 - 5000, T0 - 1, T0, T0 + 1000):
            self.assertIs(self.store.get_disruption(
                'ten_a', cancelled_id, as_of=_conv(as_of))
                ['is_active_as_of'], False, as_of)

        # Historical active-as-at at exact start includes cleared record and
        # active_past; before active start none.
        self.assertEqual(
            [row['disruption_id'] for row in
             self.store.active_as_of('ten_a', T0 - 7200)],
            [active_past['disruption_id'], cleared_id])
        self.assertEqual(
            self.store.active_as_of('ten_a', T0 - 10801), [])

        # Route-filtered active-as-at and listing; normalized route keys and
        # all status/active filters, deterministic newest-first order.
        self.assertEqual(
            [row['disruption_id'] for row in self.store.active_as_of(
                'ten_a', T0, corridor_route_label='  corridor   north ') ],
            [active_past['disruption_id']])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.active_as_of(
                'ten_a', T0 + 3600, corridor_route_label='CORRIDOR NORTH')],
            [future_id, active_past['disruption_id']])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.active_as_of(
                'ten_a', T0, corridor_route_label='corridor south')],
            [retro_id])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.active_as_of(
                'ten_a', T0, corridor_route_label='  cafe\u0301   route ')],
            [unicode_route['disruption_id']])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a')],
            [unicode_route['disruption_id'], retro_id, future_id,
             cancelled_id, active_past['disruption_id'], cleared_id])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', corridor_route_label='corridor north')],
            [future_id, active_past['disruption_id']])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', status='reported')],
            [unicode_route['disruption_id'], future_id,
             active_past['disruption_id']])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', status='confirmed')], [retro_id])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', status='cleared')], [cleared_id])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', status='cancelled')], [cancelled_id])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', active=True, as_of=T0)],
            [unicode_route['disruption_id'], retro_id, active_past['disruption_id']])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', active=False, as_of=T0)],
            [future_id, cancelled_id, cleared_id])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', corridor_route_label='Corridor North',
                disruption_type_label='FIRE', active=True, as_of=T0 + 3600)],
            [future_id])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.list_disruptions(
                'ten_a', limit=2, offset=1)],
            [retro_id, future_id])
        self.assertEqual(
            [row['disruption_id'] for row in self.store.active_as_of(
                'ten_a', T0, limit=1, offset=1)],
            [retro_id])
        self.assertEqual(
            self.store.list_disruptions('ten_a', offset=100), [])
        self.assertEqual(
            self.store.active_as_of('ten_a', T0 - 10801), [])

        # Injected clock drives default active_as_of/get; explicit as_of overrides.
        self.clock[0] = T0 + 3600
        self.assertIs(self.store.get_disruption(
            'ten_a', future_id)['is_active_as_of'], True)
        self.assertEqual(
            [row['disruption_id'] for row in
             self.store.active_as_of('ten_a')],
            [unicode_route['disruption_id'], retro_id, future_id,
             active_past['disruption_id']])
        self.assertIs(self.store.get_disruption(
            'ten_a', future_id, as_of=_conv(T0))['is_active_as_of'], False)
        self.clock[0] = T0

        # Clock-advanced clearing: half-open window [start, cleared_at) and
        # default active_as_of excludes after cleared; explicit as_of sees prior.
        later_clear = self._create(
            route='Corridor Later', dtype='closure', severity='High',
            source='Synthetic report G', reported_at=T0 - 1000,
            effective_at=None, actor='planner', at=T0)
        later_id = later_clear['disruption_id']
        cleared_later = self.store.clear_disruption(
            'ten_a', later_id, cleared_at=None, actor='ops', at=T0 + 1000)
        self.assertEqual(cleared_later['cleared_at'], _iso(T0 + 1000))
        self.assertIs(self.store.get_disruption(
            'ten_a', later_id, as_of=_conv(T0 + 999))
            ['is_active_as_of'], True)
        self.assertIs(self.store.get_disruption(
            'ten_a', later_id, as_of=_conv(T0 + 1000))
            ['is_active_as_of'], False)
        self.assertIs(self.store.get_disruption(
            'ten_a', later_id, as_of=_conv(T0))['is_active_as_of'], True)
        self.clock[0] = T0 + 1000
        self.assertNotIn(later_id,
                         [row['disruption_id'] for row in
                          self.store.active_as_of('ten_a')])
        self.clock[0] = T0

        # Filter/pagination/as_of validation.
        secret_marker = 'SYNTHETIC-A374-FILTER-SECRET-MARKER-9e3d'
        for status in ('open', '', 'Reported', 'reported '):
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.list_disruptions('ten_a', status=status)
            self.assertEqual(
                str(caught.exception),
                'status must be one of: reported, confirmed, cleared, cancelled')
        for bad_active in (1, 0, 'true', 'false', [], {}):
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.list_disruptions('ten_a', active=bad_active)
            self.assertEqual(str(caught.exception),
                             'active must be a boolean')
        for bad_label in ('', '   ', 'x' * 161, 'bad\nlabel', 12,
                          f'password={secret_marker}'):
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.list_disruptions(
                    'ten_a', corridor_route_label=bad_label)
            self.assertNotIn(secret_marker, str(caught.exception))
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.list_disruptions(
                    'ten_a', disruption_type_label=bad_label)
            self.assertNotIn(secret_marker, str(caught.exception))
        for bad_limit in (0, 501, True, '1', None, 1.5):
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.list_disruptions('ten_a', limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
            with self.assertRaises(DisruptionValidationError):
                self.store.active_as_of('ten_a', T0, limit=bad_limit)
        for bad_offset in (-1, 100001, True, '0', None, 1.5):
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.list_disruptions('ten_a', offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
            with self.assertRaises(DisruptionValidationError):
                self.store.active_as_of('ten_a', T0, offset=bad_offset)
        for bad_as_of in ('', '2026-01-01T00:00:00', 'bad-time',
                          datetime(2026, 1, 1), True, float('nan'), object()):
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.list_disruptions('ten_a', as_of=bad_as_of)
            self.assertEqual(str(caught.exception),
                             'as_of must be a timezone-aware timestamp')
            with self.assertRaises(DisruptionValidationError) as caught:
                self.store.active_as_of('ten_a', as_of=bad_as_of)
            self.assertEqual(str(caught.exception),
                             'as_of must be a timezone-aware timestamp')
        for bad_tenant in ('', None, 'bad id', 'bad\nid', 'x' * 201, 12):
            with self.assertRaises(DisruptionValidationError):
                self.store.list_disruptions(bad_tenant)
            with self.assertRaises(DisruptionValidationError):
                self.store.active_as_of(bad_tenant, T0)
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_tenant_isolation_clock_persistence_memory_privacy_and_pure_imports(self):
        # Tenant A/B same labels/type independent; foreign reads/transitions
        # generic not-found and no cross-tenant history/state changes.
        route_a = self._create(
            'ten_a', route='Shared Corridor', dtype='closure', severity='High',
            source='Synthetic report A', actor='a-planner', at=T0)
        route_b = self._create(
            'ten_b', route='Shared Corridor', dtype='closure', severity='High',
            source='Synthetic report B', actor='b-planner', at=T0)
        self.assertEqual(route_a['tenant_id'], 'ten_a')
        self.assertEqual(route_b['tenant_id'], 'ten_b')
        self.assertNotEqual(route_a['disruption_id'],
                            route_b['disruption_id'])
        self.assertIsNone(self.store.get_disruption(
            'ten_c', route_a['disruption_id']))
        self.assertEqual(self.store.list_disruptions('ten_a'),
                         [route_a])
        self.assertEqual(self.store.list_disruptions('ten_b'),
                         [route_b])
        events_b = self.store.list_history('ten_b')
        for operation in (
                lambda: self.store.confirm_disruption(
                    'ten_b', route_a['disruption_id'], actor='x', at=T0),
                lambda: self.store.cancel_disruption(
                    'ten_b', route_a['disruption_id'], actor='x', at=T0),
                lambda: self.store.clear_disruption(
                    'ten_b', route_a['disruption_id'], actor='x', at=T0)):
            with self.assertRaises(DisruptionNotFoundError) as caught:
                operation()
            self.assertEqual(str(caught.exception), 'Disruption not found')
        self.assertEqual(self.store.get_disruption(
            'ten_a', route_a['disruption_id']), route_a)
        self.assertEqual(self.store.list_history('ten_b'), events_b)
        self.assertTrue(all(row['tenant_id'] == 'ten_a'
                            for row in self.store.list_history('ten_a')))

        # Same generated id may exist independently per tenant; constant
        # generator exhaustion fails cleanly with no writes.
        id_store = PilotCorridorDisruptionRegistry(
            self.root / 'same-id.sqlite3', now=lambda: T0,
            id_generator=lambda prefix: prefix + 'a' * 24)
        self.addCleanup(id_store.close)
        same_a = id_store.create_disruption(
            'ten_a', corridor_route_label='Corridor A',
            disruption_type_label='flood', severity_label='Low',
            source_label='Synthetic A', actor='a', at=T0)
        same_b = id_store.create_disruption(
            'ten_b', corridor_route_label='Corridor B',
            disruption_type_label='fire', severity_label='High',
            source_label='Synthetic B', actor='b', at=T0)
        self.assertEqual(same_a['disruption_id'], 'disr_' + 'a' * 24)
        self.assertEqual(same_a['disruption_id'], same_b['disruption_id'])
        self.assertEqual(id_store.get_disruption(
            'ten_a', same_a['disruption_id'])['disruption_type_label'],
            'flood')
        self.assertEqual(id_store.get_disruption(
            'ten_b', same_b['disruption_id'])['disruption_type_label'],
            'fire')
        before_events = len(id_store.list_history('ten_a'))
        with self.assertRaises(DisruptionStorageError) as caught:
            id_store.create_disruption(
                'ten_a', corridor_route_label='Corridor A',
                disruption_type_label='closure', severity_label='Low',
                source_label='Synthetic A2', actor='a2', at=T0)
        self.assertEqual(str(caught.exception),
                         'Could not allocate disruption id')
        self.assertEqual(len(id_store.list_disruptions('ten_a')), 1)
        self.assertEqual(len(id_store.list_history('ten_a')), before_events)

        # Explicit aware datetime/ISO/epoch timestamps with raising clock.
        aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        expected = '2026-01-02T03:04:05.000000+00:00'
        self.assertEqual(_iso(aware.timestamp()), expected)

        def _boom():
            raise RuntimeError('clock boom')

        clock_store = PilotCorridorDisruptionRegistry(
            self.root / 'clock.sqlite3', now=_boom)
        self.addCleanup(clock_store.close)
        created_time = clock_store.create_disruption(
            'ten_times', corridor_route_label='Time Corridor',
            disruption_type_label='flood', severity_label='Moderate',
            source_label='Time source', reported_at=aware.timestamp(),
            effective_at='2026-01-02T11:04:05+08:00', actor='time-actor',
            at=aware.timestamp())
        self.assertEqual(created_time['reported_at'], expected)
        self.assertEqual(created_time['effective_at'], expected)
        self.assertEqual(created_time['updated_at'], expected)
        tid = created_time['disruption_id']
        confirmed_time = clock_store.confirm_disruption(
            'ten_times', tid, actor='time-confirm',
            at='2026-01-02T03:04:05Z')
        self.assertEqual(confirmed_time['confirmed_at'], expected)
        self.assertEqual(confirmed_time['confirmed_by'], 'time-confirm')
        cleared_time = clock_store.clear_disruption(
            'ten_times', tid, cleared_at=None, actor='time-clear', at=aware)
        self.assertEqual(cleared_time['cleared_at'], expected)
        self.assertEqual(cleared_time['cleared_by'], 'time-clear')
        self.assertEqual(
            clock_store.get_disruption('ten_times', tid, as_of=aware),
            cleared_time)
        self.assertIs(clock_store.get_disruption(
            'ten_times', tid, as_of=aware)['is_active_as_of'], False)
        # Another pending historical record for as_of timestamp forms.
        time_pending = clock_store.create_disruption(
            'ten_times', corridor_route_label='Time Pending',
            disruption_type_label='fire', severity_label='High',
            source_label='Time source 2', reported_at=aware,
            actor='time-actor', at=aware)
        self.assertIs(time_pending['is_active_as_of'], True)
        self.assertIs(clock_store.get_disruption(
            'ten_times', time_pending['disruption_id'],
            as_of='2026-01-01T00:00:00+00:00')['is_active_as_of'], False)
        self.assertIs(clock_store.get_disruption(
            'ten_times', time_pending['disruption_id'],
            as_of='2026-01-02T11:04:05+08:00')['is_active_as_of'], True)
        for operation in (
                lambda: clock_store.create_disruption(
                    'ten_times', corridor_route_label='No Clock',
                    disruption_type_label='closure', severity_label='Low',
                    source_label='No Clock Source'),
                lambda: clock_store.confirm_disruption(
                    'ten_times', time_pending['disruption_id'], actor='x'),
                lambda: clock_store.cancel_disruption(
                    'ten_times', time_pending['disruption_id'], actor='x'),
                lambda: clock_store.clear_disruption(
                    'ten_times', time_pending['disruption_id'], actor='x'),
                lambda: clock_store.get_disruption(
                    'ten_times', time_pending['disruption_id']),
                lambda: clock_store.list_disruptions('ten_times'),
                lambda: clock_store.active_as_of('ten_times')):
            with self.assertRaises(DisruptionValidationError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Disruption registry clock is invalid')
        self.assertEqual(len(clock_store.list_history('ten_times')), 4)
        bad_at_values = (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                         'bad-time', True, float('nan'), float('inf'),
                         object())
        for bad_at in bad_at_values:
            with self.assertRaises(DisruptionValidationError) as caught:
                clock_store.create_disruption(
                    'ten_times', corridor_route_label='Bad At',
                    disruption_type_label='closure', severity_label='Low',
                    source_label='Bad At Source', at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            with self.assertRaises(DisruptionValidationError) as caught:
                clock_store.get_disruption(
                    'ten_times', time_pending['disruption_id'],
                    as_of=bad_at)
            self.assertEqual(str(caught.exception),
                             'as_of must be a timezone-aware timestamp')

        # Invalid post-construction clocks/id generators fail safely; explicit
        # at/as_of still works.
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
            bad_store = PilotCorridorDisruptionRegistry(
                self.root / f'bad-clock-{index}.sqlite3', now=bad_clock)
            self.addCleanup(bad_store.close)
            for operation in (
                    lambda: bad_store.create_disruption(
                        'ten_bad_clock', corridor_route_label='Corridor',
                        disruption_type_label='closure', severity_label='Low',
                        source_label='Source'),
                    lambda: bad_store.get_disruption(
                        'ten_bad_clock', 'disr_' + '0' * 24),
                    lambda: bad_store.list_disruptions('ten_bad_clock'),
                    lambda: bad_store.active_as_of('ten_bad_clock')):
                with self.assertRaises(DisruptionValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Disruption registry clock is invalid')
            explicit = bad_store.create_disruption(
                'ten_bad_clock', corridor_route_label='Corridor',
                disruption_type_label='closure', severity_label='Low',
                source_label='Source', at=aware)
            self.assertEqual(explicit['reported_at'], expected)
            self.assertIs(bad_store.get_disruption(
                'ten_bad_clock', explicit['disruption_id'], as_of=aware)
                ['is_active_as_of'], True)
        for bad_now in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotCorridorDisruptionRegistry(self.store_path, now=bad_now)
            self.assertEqual(str(caught.exception), 'now must be callable')
        for bad_generator in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotCorridorDisruptionRegistry(
                    self.store_path, id_generator=bad_generator)
            self.assertEqual(str(caught.exception),
                             'id_generator must be callable')
        for bad_generator in (lambda prefix: 'bad-id',
                              lambda prefix: 123):
            gen_store = PilotCorridorDisruptionRegistry(
                self.root / 'bad-gen.sqlite3', now=lambda: T0,
                id_generator=bad_generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(DisruptionValidationError) as caught:
                gen_store.create_disruption(
                    'ten_gen', corridor_route_label='Corridor',
                    disruption_type_label='closure', severity_label='Low',
                    source_label='Source', at=T0)
            self.assertEqual(str(caught.exception),
                             'Disruption id generator is invalid')
            self.assertEqual(gen_store.list_disruptions('ten_gen'), [])
            self.assertEqual(gen_store.list_history('ten_gen'), [])

        # Persistence over reopen, privacy, SQLite triggers.
        persist_reported = self._create(
            'ten_persist', route='Persist Route', dtype='flood',
            severity='Moderate', source='Persist source',
            reported_at=T0 - 3600, actor='persist-planner', at=T0)
        persist_cleared = self._create(
            'ten_persist', route='Persist Route', dtype='closure',
            severity='High', source='Persist source 2',
            reported_at=T0 - 7200, effective_at=T0 - 3600, actor='persist-2',
            at=T0)
        self.store.clear_disruption(
            'ten_persist', persist_cleared['disruption_id'],
            cleared_at=T0 - 100, actor='persist-clear', at=T0 + 10)
        before_record = self.store.get_disruption(
            'ten_persist', persist_reported['disruption_id'])
        before_history = self.store.list_history('ten_persist')
        self.assertEqual(stat.S_IMODE(os.stat(self.store_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        self.store.close()
        self.store.close()  # idempotent
        reopened = PilotCorridorDisruptionRegistry(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(
            reopened.get_disruption(
                'ten_persist', persist_reported['disruption_id']),
            before_record)
        self.assertEqual(reopened.list_history('ten_persist'), before_history)
        self.assertEqual(
            [row['disruption_id'] for row in
             reopened.active_as_of('ten_persist', T0)],
            [persist_reported['disruption_id']])
        confirmed_after = reopened.confirm_disruption(
            'ten_persist', persist_reported['disruption_id'],
            actor='persist-confirm', at=T0 + 20)
        self.assertEqual(confirmed_after['status'], 'confirmed')
        self.assertEqual(confirmed_after['revision'], 2)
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
                    f'DELETE FROM {DISRUPTIONS_TABLE} WHERE disruption_id=?',
                    (persist_reported['disruption_id'],))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {DISRUPTIONS_TABLE} SET status=? '
                    'WHERE disruption_id=?',
                    ('reported', persist_cleared['disruption_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE {DISRUPTIONS_TABLE} SET status=?, revision=? '
                    'WHERE disruption_id=?',
                    ('confirmed', 3, persist_cleared['disruption_id']))
        finally:
            connection.close()

        # :memory:, context manager, closed-store storage errors.
        memory = PilotCorridorDisruptionRegistry(
            ':memory:', now=lambda: _dt(T0))
        self.addCleanup(memory.close)
        mem_created = memory.create_disruption(
            'ten_mem', corridor_route_label='Mem Corridor',
            disruption_type_label='closure', severity_label='High',
            source_label='Mem source', actor='mem-actor')
        self.assertEqual(mem_created['reported_at'], _iso(T0))
        mem_cleared = memory.clear_disruption(
            'ten_mem', mem_created['disruption_id'], actor='mem-clear',
            at=T0 + 10)
        self.assertEqual(mem_cleared['cleared_at'], _iso(T0 + 10))
        with PilotCorridorDisruptionRegistry(':memory:', now=lambda: T0) as scoped:
            scoped.create_disruption(
                'ten_scoped', corridor_route_label='Scoped',
                disruption_type_label='flood', severity_label='Low',
                source_label='Scoped source')
        with self.assertRaises(DisruptionStorageError):
            scoped.get_disruption('ten_scoped', 'disr_' + 'a' * 24)
        memory.close()
        valid_mem_id = mem_created['disruption_id']
        for operation in (
                lambda: memory.create_disruption(
                    'ten_mem', corridor_route_label='Other',
                    disruption_type_label='closure', severity_label='Low',
                    source_label='Other source'),
                lambda: memory.confirm_disruption(
                    'ten_mem', valid_mem_id, actor='x'),
                lambda: memory.clear_disruption(
                    'ten_mem', valid_mem_id, actor='x'),
                lambda: memory.cancel_disruption(
                    'ten_mem', valid_mem_id, actor='x'),
                lambda: memory.get_disruption('ten_mem', valid_mem_id),
                lambda: memory.list_disruptions('ten_mem'),
                lambda: memory.active_as_of('ten_mem'),
                lambda: memory.list_history('ten_mem'),
                lambda: memory.get_history('ten_mem', valid_mem_id)):
            with self.assertRaises(DisruptionStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Disruption registry storage unavailable')

        # History filters/aliases/validation; strict list/history validation.
        history_all = self.store.list_history('ten_persist')
        self.assertEqual(self.store.list_events('ten_persist'), history_all)
        self.assertEqual(self.store.list_audit('ten_persist'), history_all)
        self.assertEqual(
            [row['action'] for row in history_all],
            ['reported', 'reported', 'cleared', 'confirmed'])
        first_event = history_all[0]['event_id']
        self.assertEqual(
            [row['event_id'] for row in history_all],
            [first_event, first_event + 1, first_event + 2,
             first_event + 3])
        self.assertEqual(
            [row['action'] for row in self.store.list_history(
                'ten_persist', action='reported')],
            ['reported', 'reported'])
        self.assertEqual(
            [row['event_id'] for row in self.store.list_history(
                'ten_persist', limit=2, offset=1)],
            [first_event + 1, first_event + 2])
        self.assertEqual(
            self.store.get_history(
                'ten_persist', persist_cleared['disruption_id']),
            self.store.list_history(
                'ten_persist',
                disruption_id=persist_cleared['disruption_id']))
        self.assertEqual(
            self.store.list_history(
                'ten_persist', disruption_id='disr_' + '0' * 24), [])
        with self.assertRaises(DisruptionValidationError) as caught:
            self.store.list_history('ten_persist', action='deleted')
        self.assertEqual(
            str(caught.exception),
            'action must be one of: reported, confirmed, cleared, cancelled')
        with self.assertRaises(DisruptionValidationError) as caught:
            self.store.list_history('ten_persist', disruption_id='bad id')
        self.assertEqual(str(caught.exception), 'disruption_id is invalid')
        for bad_limit in (0, 501, True, '1', None, 1.5):
            with self.assertRaises(DisruptionValidationError):
                self.store.list_history('ten_persist', limit=bad_limit)
            with self.assertRaises(DisruptionValidationError):
                self.store.list_disruptions('ten_persist', limit=bad_limit)
        for bad_offset in (-1, 100001, True, '0', None, 1.5):
            with self.assertRaises(DisruptionValidationError):
                self.store.list_history('ten_persist', offset=bad_offset)
            with self.assertRaises(DisruptionValidationError):
                self.store.list_disruptions('ten_persist', offset=bad_offset)

        # Public constants/exports and pure stdlib/SQLite AST import guard.
        self.assertEqual(DISRUPTION_ID_PREFIX, 'disr_')
        self.assertEqual(DISRUPTION_ID_PATTERN, r'^disr_[0-9a-f]{24}$')
        self.assertEqual(LIFECYCLE_STATUSES, (
            'reported', 'confirmed', 'cleared', 'cancelled'))
        self.assertEqual(EVENT_ACTIONS, (
            'reported', 'confirmed', 'cleared', 'cancelled'))
        self.assertEqual((DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT,
                          MAX_LIST_OFFSET), (200, 500, 100000))
        self.assertIn('Caller-supplied labels only', CALLER_LABELS_ONLY_NOTICE)
        self.assertIn('does not fetch live road or weather data',
                      CALLER_LABELS_ONLY_NOTICE)
        self.assertIn('does not assert that a real closure',
                      CALLER_LABELS_ONLY_NOTICE)
        self.assertIs(PilotCorridorDisruptionRegistryStore,
                      PilotCorridorDisruptionRegistry)
        self.assertIs(CorridorDisruptionRegistry,
                      PilotCorridorDisruptionRegistry)
        self.assertIs(DisruptionRegistry, PilotCorridorDisruptionRegistry)
        for name in ('DisruptionRegistryError', 'DisruptionValidationError',
                     'DisruptionNotFoundError', 'DisruptionStateError',
                     'DisruptionStorageError',
                     'PilotCorridorDisruptionRegistry',
                     'PilotCorridorDisruptionRegistryStore',
                     'CorridorDisruptionRegistry', 'DisruptionRegistry',
                     'CALLER_LABELS_ONLY_NOTICE'):
            self.assertTrue(hasattr(disruption_mod, name), name)
        for constant in (MAX_TENANT_ID_LENGTH, MAX_DISRUPTION_ID_LENGTH,
                         MAX_LABEL_CHARS, MAX_ACTOR_CHARS):
            self.assertIsInstance(constant, (int, float))
        source = Path(disruption_mod.__file__).read_text(encoding='utf-8')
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
        for forbidden_import in ('urllib', 'requests', 'road_watch',
                                 'road_monitor', 'weather', 'mapped_route',
                                 'mining_domain', 'pilot_route_registry',
                                 'pilot_incidents', 'pilot_availability'):
            self.assertNotIn(forbidden_import, imported)
        for forbidden in ('send', 'notify', 'deliver', 'smtp', 'webhook',
                          'request', 'email', 'fetch', 'urlopen'):
            self.assertFalse(hasattr(disruption_mod, forbidden), forbidden)
        # Exact session opportunistically checks persistent exported notice.
        self.assertTrue(CALLER_LABELS_ONLY_NOTICE)
        # Session's `time` import name is not shadowed in public namespace.
        self.assertNotIn('time', PUBLIC_FIELDS)
        self.assertNotIn('datetime', PUBLIC_FIELDS)


if __name__ == '__main__':
    unittest.main()
