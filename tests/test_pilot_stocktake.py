"""A361 focused synthetic tests: pilot tenant/site fuel stocktake backend.

Disposable SQLite, injected clocks, deterministic ids, synthetic sites/actors
and no actual fuel movement, delivery, network, email, deployment or external
calls. Covers caller-supplied recorded litres, physical count litres,
deterministic variance litres/percent and tolerance threshold, status
lifecycle open/submitted/approved/rejected, approver separation from submitter,
strict tenant/site isolation, append-only audit-ready history and secret-free
errors for ``corridor_lifeline/pilot_stocktake.py``.
"""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_stocktake as pst

UTC = timezone.utc
TENANT_A = 'ten_a361'
TENANT_B = 'ten_b361'
SITE = 'site-stocktake-a'
ACTOR = 'synthetic-a361-operator@example.invalid'
ACTOR_B = 'synthetic-a361-approver@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A361-SECRET-MARKER-4d8f'
SECRET_TEXT = f'password={SECRET_MARKER}'
RECORDED = 100000
TOLERANCE = 5.0


class PilotStocktakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'stocktake.sqlite3'
        self.counter = [0]

        def next_id(prefix):
            self.counter[0] += 1
            return prefix + format(self.counter[0], '024x')

        self.clock = [datetime(2026, 8, 1, 9, 0, tzinfo=UTC)]
        self.store = pst.PilotStocktakeStore(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id)
        self.addCleanup(self.store.close)

    def open_s(self, tenant=TENANT_A, *, site=SITE, recorded=RECORDED,
               tolerance=TOLERANCE, created_by=ACTOR, at=None):
        return self.store.open_session(
            tenant, site_id=site, recorded_litres=recorded,
            tolerance_percent=tolerance, created_by=created_by, at=at)

    def submit_s(self, session_id, *, physical=95000, submitted_by=ACTOR_B,
                 tenant=TENANT_A, at=None):
        return self.store.submit_session(
            tenant, session_id, physical_litres=physical,
            submitted_by=submitted_by, at=at)

    @staticmethod
    def snapshot(record):
        return {key: value for key, value in record.items()
                if key != 'audit_events'}

    def test_open_session_pure_variance_and_input_validation(self):
        self.assertEqual(pst.compute_stocktake_variance(1000, 1050, 5.0), {
            'recorded_litres': 1000.0,
            'physical_litres': 1050.0,
            'variance_litres': 50.0,
            'variance_percent': 5.0,
            'tolerance_percent': 5.0,
            'within_tolerance': True,
            'tolerance_exceeded': False,
        })
        self.assertEqual(pst.compute_stocktake_variance(1000, 950, 5.0), {
            'recorded_litres': 1000.0,
            'physical_litres': 950.0,
            'variance_litres': -50.0,
            'variance_percent': -5.0,
            'tolerance_percent': 5.0,
            'within_tolerance': True,
            'tolerance_exceeded': False,
        })
        outside = pst.compute_stocktake_variance(1000, 1050.01, 5.0)
        self.assertEqual(outside['variance_litres'], 50.01)
        self.assertEqual(outside['variance_percent'], 5.001)
        self.assertFalse(outside['within_tolerance'])
        self.assertTrue(outside['tolerance_exceeded'])
        zero = pst.compute_stocktake_variance(1000, 1000, 0)
        self.assertEqual(zero['variance_litres'], 0.0)
        self.assertEqual(zero['variance_percent'], 0.0)
        self.assertTrue(zero['within_tolerance'])
        self.assertFalse(zero['tolerance_exceeded'])
        rounded = pst.compute_stocktake_variance(1000, 1000.1234567, 0.02)
        self.assertEqual(rounded['variance_litres'], 0.123457)
        self.assertEqual(rounded['variance_percent'], 0.012346)
        self.assertTrue(rounded['within_tolerance'])
        normalized = pst.compute_stocktake_variance(1000, 999.9999999, 0)
        self.assertEqual(normalized['variance_litres'], 0.0)
        self.assertEqual(normalized['variance_percent'], 0.0)
        self.assertEqual(normalized['variance_litres'], 0.0)
        self.assertNotEqual(str(normalized['variance_litres']), '-0.0')
        for recorded, physical, tolerance in (
            (0, 0, 0), (-1, 0, 0), (1000, -1, 0), (1000, 0, -1),
            (True, 0, 0), (1000, False, 0), ('1000', 0, 0),
            (1000, '0', 0), (1000, 0, '5'), (None, 0, 0),
            (float('nan'), 0, 0), (float('inf'), 0, 0),
            (1000, float('nan'), 0), (1000, float('inf'), 0),
            (1000, 0, float('nan')), (1000, 0, float('inf')),
            (10 ** 400, 0, 0), (pst.MAX_LITRES + 1, 0, 0),
            (1000, pst.MAX_LITRES + 1, 0),
            (1000, 0, pst.MAX_PERCENT + 1),
            (SECRET_TEXT, 0, 0), (1000, SECRET_TEXT, 0),
            (1000, 0, SECRET_TEXT),
        ):
            with self.subTest(recorded=recorded, physical=physical,
                              tolerance=tolerance):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    pst.compute_stocktake_variance(recorded, physical, tolerance)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        opened = self.open_s(
            site='  site-stocktake-a  ', created_by='  ' + ACTOR + '  ')
        self.assertEqual(opened['session_id'], 'stk_' + '0' * 23 + '1')
        self.assertEqual(opened['tenant_id'], TENANT_A)
        self.assertEqual(opened['site_id'], SITE)
        self.assertEqual(opened['status'], 'open')
        self.assertTrue(opened['is_open'])
        self.assertFalse(opened['is_submitted'])
        self.assertFalse(opened['is_approved'])
        self.assertFalse(opened['is_rejected'])
        self.assertEqual(opened['recorded_litres'], 100000.0)
        self.assertEqual(opened['tolerance_percent'], 5.0)
        self.assertIsNone(opened['physical_litres'])
        self.assertIsNone(opened['variance_litres'])
        self.assertIsNone(opened['variance_percent'])
        self.assertIsNone(opened['within_tolerance'])
        self.assertIsNone(opened['tolerance_exceeded'])
        self.assertEqual(opened['revision'], 1)
        self.assertEqual(opened['created_by'], ACTOR)
        self.assertEqual(opened['created_at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(opened['updated_by'], ACTOR)
        self.assertEqual(opened['updated_at'], '2026-08-01T09:00:00+00:00')
        self.assertIsNone(opened['submitted_by'])
        self.assertIsNone(opened['submitted_at'])
        self.assertIsNone(opened['decided_by'])
        self.assertIsNone(opened['decided_at'])
        self.assertIsNone(opened['decision_reason'])
        self.assertFalse(opened['fuel_movement_performed'])
        self.assertEqual(opened['external_calls'], 0)
        self.assertEqual(len(opened['audit_events']), 1)
        event = opened['audit_events'][0]
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['session_id'], opened['session_id'])
        self.assertEqual(event['site_id'], SITE)
        self.assertEqual(event['action'], 'opened')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(event['detail'], {'after': self.snapshot(opened)})
        self.assertEqual(self.store.get_session(TENANT_A, opened['session_id']),
                         opened)
        self.assertEqual(self.store.list_sessions(TENANT_A), [opened])
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0], event)
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        baseline_sessions = self.store.list_sessions(TENANT_A)
        baseline_history = self.store.list_history(TENANT_A)
        bad_tenants = (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                       't' * 201, 123)
        for tenant in bad_tenants:
            with self.assertRaises(pst.StocktakeValidationError):
                self.open_s(tenant=tenant)
        bad_sites = (None, '', '   ', 's' * 129, '=SITE', '+SITE', '-SITE',
                     '@SITE', "'SITE", 'site\nname', 123, SECRET_TEXT)
        for site in bad_sites:
            with self.subTest(site=site):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.open_s(site=site)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for recorded in (0, -1, True, '1000', None, float('nan'),
                         float('inf'), 10 ** 400, pst.MAX_LITRES + 1,
                         SECRET_TEXT):
            with self.subTest(recorded=recorded):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.open_s(recorded=recorded)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for tolerance in (-0.1, True, '5', None, float('nan'),
                          float('inf'), 10 ** 400, pst.MAX_PERCENT + 1,
                          SECRET_TEXT):
            with self.subTest(tolerance=tolerance):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.open_s(tolerance=tolerance)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for creator in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                        SECRET_TEXT):
            with self.subTest(creator=creator):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.open_s(created_by=creator)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in (True, 'not-a-date', datetime(2026, 8, 1),
                       float('nan'), SECRET_TEXT):
            with self.assertRaises(pst.StocktakeValidationError) as caught:
                self.open_s(site='site-bad-at', at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.list_sessions(TENANT_A), baseline_sessions)
        self.assertEqual(self.store.list_history(TENANT_A), baseline_history)

        for kwargs in ({'now': 'not-callable'},
                       {'id_generator': 'not-callable'}):
            with self.assertRaises(pst.StocktakeValidationError):
                pst.PilotStocktakeStore(':memory:', **kwargs)
        bad_clock = pst.PilotStocktakeStore(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(pst.StocktakeValidationError) as caught:
            bad_clock.open_session(
                TENANT_A, site_id=SITE, recorded_litres=1000,
                created_by=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (lambda prefix: 123,
                          lambda prefix: (_ for _ in ()).throw(
                              RuntimeError(SECRET_TEXT))):
            store = pst.PilotStocktakeStore(
                ':memory:', id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(pst.StocktakeValidationError) as caught:
                store.open_session(
                    TENANT_A, site_id=SITE, recorded_litres=1000,
                    created_by=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_path = Path(self.tmp.name) / 'directory-not-a-db'
        bad_path.mkdir()
        with self.assertRaises(pst.StocktakeStorageError) as caught:
            pst.PilotStocktakeStore(bad_path).close()
        self.assertEqual(str(caught.exception), 'Stocktake storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = pst.PilotStocktakeStore(':memory:')
        closed.close()
        with self.assertRaises(pst.StocktakeStorageError):
            closed.get_session(TENANT_A, opened['session_id'])
        with self.assertRaises(pst.StocktakeStorageError):
            closed.list_sessions(TENANT_A)
        with self.assertRaises(pst.StocktakeStorageError):
            closed.open_session(
                TENANT_A, site_id=SITE, recorded_litres=1000,
                created_by=ACTOR)

    def test_submit_variance_tolerance_and_state_errors(self):
        first = self.open_s()
        submitted = self.submit_s(
            first['session_id'], physical=95000, submitted_by=ACTOR_B,
            at='2026-08-01T10:00:00Z')
        self.assertEqual(submitted['status'], 'submitted')
        self.assertTrue(submitted['is_submitted'])
        self.assertFalse(submitted['is_open'])
        self.assertEqual(submitted['physical_litres'], 95000.0)
        self.assertEqual(submitted['variance_litres'], -5000.0)
        self.assertEqual(submitted['variance_percent'], -5.0)
        self.assertEqual(submitted['tolerance_percent'], 5.0)
        self.assertTrue(submitted['within_tolerance'])
        self.assertFalse(submitted['tolerance_exceeded'])
        self.assertEqual(submitted['revision'], 2)
        self.assertEqual(submitted['submitted_by'], ACTOR_B)
        self.assertEqual(submitted['submitted_at'],
                         '2026-08-01T10:00:00+00:00')
        self.assertEqual(submitted['updated_by'], ACTOR_B)
        self.assertEqual(submitted['updated_at'],
                         '2026-08-01T10:00:00+00:00')
        self.assertEqual(submitted['created_by'], ACTOR)
        self.assertEqual(submitted['created_at'],
                         '2026-08-01T09:00:00+00:00')
        self.assertIsNone(submitted['decided_by'])
        self.assertIsNone(submitted['decided_at'])
        self.assertIsNone(submitted['decision_reason'])
        self.assertFalse(submitted['fuel_movement_performed'])
        self.assertEqual(submitted['external_calls'], 0)
        self.assertEqual([e['action'] for e in submitted['audit_events']],
                         ['opened', 'submitted'])
        event = submitted['audit_events'][1]
        self.assertEqual(event['actor'], ACTOR_B)
        self.assertEqual(event['at'], '2026-08-01T10:00:00+00:00')
        self.assertEqual(event['detail'], {
            'before': self.snapshot(first),
            'after': self.snapshot(submitted),
            'revision': 2,
        })
        self.assertEqual(self.store.get_session(TENANT_A, first['session_id']),
                         submitted)

        outside = self.open_s(
            site='site-outside', recorded=1000, tolerance=1.0)
        submitted_out = self.submit_s(
            outside['session_id'], physical=1020, submitted_by=ACTOR,
            at='2026-08-01T10:01:00Z')
        self.assertEqual(submitted_out['variance_litres'], 20.0)
        self.assertEqual(submitted_out['variance_percent'], 2.0)
        self.assertFalse(submitted_out['within_tolerance'])
        self.assertTrue(submitted_out['tolerance_exceeded'])
        zero_physical = self.open_s(
            site='site-zero', recorded=1000, tolerance=0)
        zero_out = self.submit_s(
            zero_physical['session_id'], physical=0, submitted_by=ACTOR_B,
            at='2026-08-01T10:02:00Z')
        self.assertEqual(zero_out['variance_litres'], -1000.0)
        self.assertEqual(zero_out['variance_percent'], -100.0)
        self.assertFalse(zero_out['within_tolerance'])
        self.assertTrue(zero_out['tolerance_exceeded'])

        # Invalid physical/submitter/at never mutates an open session.
        pending = self.open_s(site='site-pending')
        before_pending = self.store.get_session(TENANT_A, pending['session_id'])
        before_history = self.store.list_history(TENANT_A)
        for bad_physical in (-1, True, '95000', None, float('nan'),
                             float('inf'), 10 ** 400,
                             pst.MAX_LITRES + 1, SECRET_TEXT):
            with self.subTest(physical=bad_physical):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.submit_s(
                        pending['session_id'], physical=bad_physical,
                        submitted_by=ACTOR_B)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_submitter in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                              SECRET_TEXT):
            with self.subTest(submitter=bad_submitter):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.submit_s(
                        pending['session_id'], physical=90000,
                        submitted_by=bad_submitter)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in ('2026-08-01T10:00:00', datetime(2026, 8, 1),
                       'bad', float('nan'), SECRET_TEXT):
            with self.assertRaises(pst.StocktakeValidationError) as caught:
                self.submit_s(
                    pending['session_id'], physical=90000,
                    submitted_by=ACTOR_B, at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pst.StocktakeValidationError):
            self.submit_s('bad id', physical=90000, submitted_by=ACTOR_B)
        missing = 'stk_' + 'f' * 24
        with self.assertRaises(pst.StocktakeNotFoundError) as caught:
            self.submit_s(missing, physical=90000, submitted_by=ACTOR_B)
        self.assertEqual(str(caught.exception), 'Stocktake session not found')
        self.assertEqual(self.store.get_session(TENANT_A, pending['session_id']),
                         before_pending)
        self.assertEqual(self.store.list_history(TENANT_A), before_history)

        after_valid = self.submit_s(
            pending['session_id'], physical=90000, submitted_by=ACTOR,
            at='2026-08-01T10:05:00Z')
        self.assertEqual(after_valid['status'], 'submitted')
        again_before = self.store.get_session(TENANT_A, pending['session_id'])
        again_history = self.store.list_history(TENANT_A)
        with self.assertRaises(pst.StocktakeStateError) as caught:
            self.submit_s(
                pending['session_id'], physical=80000, submitted_by=ACTOR_B)
        self.assertEqual(str(caught.exception),
                         'Stocktake session has already been submitted')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'stocktake_state_error')
        self.assertEqual(self.store.get_session(TENANT_A, pending['session_id']),
                         again_before)
        self.assertEqual(self.store.list_history(TENANT_A), again_history)

        # Decisions before submit are state errors without mutation/history.
        early = self.open_s(site='site-early')
        early_before = self.store.get_session(TENANT_A, early['session_id'])
        early_history = self.store.list_history(TENANT_A)
        for action in (
            lambda: self.store.approve_session(
                TENANT_A, early['session_id'], approver=ACTOR_B),
            lambda: self.store.reject_session(
                TENANT_A, early['session_id'], approver=ACTOR_B,
                reason='Synthetic early rejection'),
        ):
            with self.assertRaises(pst.StocktakeStateError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Stocktake session has not been submitted')
        self.assertEqual(self.store.get_session(TENANT_A, early['session_id']),
                         early_before)
        self.assertEqual(self.store.list_history(TENANT_A), early_history)

    def test_two_person_approval_rejection_separation_and_finality(self):
        first = self.open_s(created_by=ACTOR)
        submitted = self.submit_s(
            first['session_id'], physical=95000, submitted_by=ACTOR,
            at='2026-08-01T10:00:00Z')
        self.assertEqual(submitted['status'], 'submitted')
        before = self.store.get_session(TENANT_A, first['session_id'])
        history_before = self.store.list_history(TENANT_A)
        for approver in (ACTOR, ACTOR.upper(), f'  {ACTOR}  ',
                         ACTOR.swapcase()):
            with self.subTest(approver=approver):
                with self.assertRaises(pst.StocktakeSeparationError) as caught:
                    self.store.approve_session(
                        TENANT_A, first['session_id'], approver=approver,
                        reason='Self approval must fail',
                        at='2026-08-01T11:00:00Z')
                self.assertEqual(str(caught.exception),
                                 'Approver must differ from the submitter')
                self.assertEqual(caught.exception.status, 409)
                self.assertEqual(caught.exception.code,
                                 'stocktake_separation_required')
                self.assertEqual(self.store.get_session(
                    TENANT_A, first['session_id']), before)
                self.assertEqual(self.store.list_history(TENANT_A),
                                 history_before)
        with self.assertRaises(pst.StocktakeSeparationError) as caught:
            self.store.reject_session(
                TENANT_A, first['session_id'], approver=ACTOR.swapcase(),
                reason='Self rejection must fail', at='2026-08-01T11:00:00Z')
        self.assertEqual(str(caught.exception),
                         'Approver must differ from the submitter')
        self.assertEqual(self.store.get_session(TENANT_A, first['session_id']),
                         before)
        self.assertEqual(self.store.list_history(TENANT_A), history_before)

        approved = self.store.approve_session(
            TENANT_A, first['session_id'],
            approver='  ' + ACTOR_B.upper() + '  ',
            reason=' Synthetic approved after review ',
            at='2026-08-01T11:00:00Z')
        self.assertEqual(approved['status'], 'approved')
        self.assertTrue(approved['is_approved'])
        self.assertFalse(approved['is_submitted'])
        self.assertEqual(approved['decided_by'], ACTOR_B.upper())
        self.assertEqual(approved['decided_at'],
                         '2026-08-01T11:00:00+00:00')
        self.assertEqual(approved['decision_reason'],
                         'Synthetic approved after review')
        self.assertEqual(approved['revision'], 3)
        self.assertEqual(approved['updated_by'], ACTOR_B.upper())
        self.assertEqual(approved['updated_at'],
                         '2026-08-01T11:00:00+00:00')
        self.assertEqual(approved['physical_litres'], 95000.0)
        self.assertEqual(approved['variance_litres'], -5000.0)
        self.assertEqual(approved['variance_percent'], -5.0)
        self.assertFalse(approved['fuel_movement_performed'])
        self.assertEqual(approved['external_calls'], 0)
        self.assertEqual([e['action'] for e in approved['audit_events']],
                         ['opened', 'submitted', 'approved'])
        event = approved['audit_events'][2]
        self.assertEqual(event['actor'], ACTOR_B.upper())
        self.assertEqual(event['at'], '2026-08-01T11:00:00+00:00')
        self.assertEqual(event['detail'], {
            'before': self.snapshot(before),
            'after': self.snapshot(approved),
            'reason': 'Synthetic approved after review',
            'revision': 3,
        })
        final_before = self.store.get_session(TENANT_A, first['session_id'])
        final_history = self.store.list_history(TENANT_A)
        for action in (
            lambda: self.store.approve_session(
                TENANT_A, first['session_id'], approver=ACTOR_B),
            lambda: self.store.reject_session(
                TENANT_A, first['session_id'], approver=ACTOR_B,
                reason='Synthetic late rejection'),
        ):
            with self.assertRaises(pst.StocktakeStateError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Stocktake session is already decided')
        self.assertEqual(self.store.get_session(TENANT_A, first['session_id']),
                         final_before)
        self.assertEqual(self.store.list_history(TENANT_A), final_history)

        second = self.open_s(
            site='site-rejection', recorded=2000, tolerance=0.5,
            created_by=ACTOR)
        second_sub = self.submit_s(
            second['session_id'], physical=1980, submitted_by=ACTOR,
            at='2026-08-01T10:00:00Z')
        self.assertFalse(second_sub['within_tolerance'])
        self.assertTrue(second_sub['tolerance_exceeded'])
        rejected = self.store.reject_session(
            TENANT_A, second['session_id'], approver=ACTOR_B,
            reason=' Synthetic count outside tolerance ',
            at='2026-08-01T11:10:00Z')
        self.assertEqual(rejected['status'], 'rejected')
        self.assertTrue(rejected['is_rejected'])
        self.assertFalse(rejected['is_approved'])
        self.assertEqual(rejected['decided_by'], ACTOR_B)
        self.assertEqual(rejected['decided_at'],
                         '2026-08-01T11:10:00+00:00')
        self.assertEqual(rejected['decision_reason'],
                         'Synthetic count outside tolerance')
        self.assertEqual(rejected['revision'], 3)
        self.assertEqual([e['action'] for e in rejected['audit_events']],
                         ['opened', 'submitted', 'rejected'])
        self.assertEqual(rejected['audit_events'][2]['detail']['reason'],
                         'Synthetic count outside tolerance')
        reject_before = self.store.get_session(TENANT_A, second['session_id'])
        reject_history = self.store.list_history(TENANT_A)
        for action in (
            lambda: self.store.reject_session(
                TENANT_A, second['session_id'], approver=ACTOR_B,
                reason='Again'),
            lambda: self.store.approve_session(
                TENANT_A, second['session_id'], approver=ACTOR_B),
        ):
            with self.assertRaises(pst.StocktakeStateError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Stocktake session is already decided')
        self.assertEqual(self.store.get_session(TENANT_A, second['session_id']),
                         reject_before)
        self.assertEqual(self.store.list_history(TENANT_A), reject_history)

        # Approval reason is optional.
        third = self.open_s(site='site-optional-reason')
        self.submit_s(
            third['session_id'], physical=100000, submitted_by=ACTOR,
            at='2026-08-01T10:00:00Z')
        approved_none = self.store.approve_session(
            TENANT_A, third['session_id'], approver=ACTOR_B,
            at='2026-08-01T11:20:00Z')
        self.assertEqual(approved_none['status'], 'approved')
        self.assertIsNone(approved_none['decision_reason'])
        self.assertIsNone(approved_none['audit_events'][-1]['detail']['reason'])

        # Recorded-by may approve another person's submission; only the
        # approver-versus-submitter identity rule applies.
        fourth = self.open_s(
            site='site-other-creator', created_by=ACTOR_B)
        self.submit_s(
            fourth['session_id'], physical=100000, submitted_by=ACTOR,
            at='2026-08-01T10:00:00Z')
        approved_fourth = self.store.approve_session(
            TENANT_A, fourth['session_id'], approver=ACTOR_B,
            at='2026-08-01T11:25:00Z')
        self.assertEqual(approved_fourth['status'], 'approved')

        # Invalid rejection reasons/approvers/reasons are secret-free and
        # never mutate the submitted session.
        fifth = self.open_s(site='site-invalid-reasons')
        self.submit_s(
            fifth['session_id'], physical=99000, submitted_by=ACTOR,
            at='2026-08-01T10:00:00Z')
        fifth_before = self.store.get_session(TENANT_A, fifth['session_id'])
        fifth_history = self.store.list_history(TENANT_A)
        for bad_reason in (None, '', '   ', 123, 'bad\nreason',
                           SECRET_TEXT, 'r' * 501):
            with self.subTest(reason=bad_reason):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.store.reject_session(
                        TENANT_A, fifth['session_id'], approver=ACTOR_B,
                        reason=bad_reason)
                if bad_reason in (None, '', '   '):
                    self.assertEqual(str(caught.exception),
                                     'Rejection reason is required')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_approver in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                             SECRET_TEXT):
            with self.subTest(approver=bad_approver):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.store.approve_session(
                        TENANT_A, fifth['session_id'], approver=bad_approver)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    self.store.reject_session(
                        TENANT_A, fifth['session_id'], approver=bad_approver,
                        reason='Synthetic reason')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_reason in (123, 'bad\nreason', SECRET_TEXT, 'r' * 501):
            with self.assertRaises(pst.StocktakeValidationError) as caught:
                self.store.approve_session(
                    TENANT_A, fifth['session_id'], approver=ACTOR_B,
                    reason=bad_reason)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.get_session(TENANT_A, fifth['session_id']),
                         fifth_before)
        self.assertEqual(self.store.list_history(TENANT_A), fifth_history)
        rejected_fifth = self.store.reject_session(
            TENANT_A, fifth['session_id'], approver=ACTOR_B,
            reason=' Synthetic final rejection ',
            at='2026-08-01T11:30:00Z')
        self.assertEqual(rejected_fifth['status'], 'rejected')
        self.assertEqual(rejected_fifth['decision_reason'],
                         'Synthetic final rejection')

    def test_strict_tenant_isolation_same_ids_foreign_missing_filters(self):
        isolated_path = Path(self.tmp.name) / 'tenant-isolation.sqlite3'
        ids = iter([
            'stk_' + 'a' * 24,  # tenant A first
            'stk_' + 'a' * 24,  # tenant B same id independent
            'stk_' + 'b' * 24,  # tenant A second
            'stk_' + 'c' * 24,  # tenant B second (foreign-only for A)
        ])
        store = pst.PilotStocktakeStore(
            isolated_path, now=lambda: datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
            id_generator=lambda prefix: next(ids))
        self.addCleanup(store.close)
        a_first = store.open_session(
            TENANT_A, site_id=SITE, recorded_litres=1000,
            tolerance_percent=5.0, created_by=ACTOR)
        b_first = store.open_session(
            TENANT_B, site_id=SITE, recorded_litres=2000,
            tolerance_percent=2.0, created_by=ACTOR_B)
        a_second = store.open_session(
            TENANT_A, site_id=SITE, recorded_litres=3000,
            tolerance_percent=1.0, created_by=ACTOR)
        b_second = store.open_session(
            TENANT_B, site_id='site-b-only', recorded_litres=4000,
            tolerance_percent=0.0, created_by=ACTOR_B)
        self.assertEqual(a_first['session_id'], b_first['session_id'])
        self.assertEqual(
            [item['session_id'] for item in store.list_sessions(TENANT_A)],
            [a_second['session_id'], a_first['session_id']])
        self.assertEqual(
            [item['session_id'] for item in store.list_sessions(TENANT_B)],
            [b_second['session_id'], b_first['session_id']])
        self.assertEqual(len(store.list_sessions(TENANT_A, site_id=SITE)), 2)
        self.assertEqual(
            store.list_sessions(TENANT_A, site_id='site-b-only'), [])
        self.assertEqual(
            [item['session_id'] for item in store.list_sessions(
                TENANT_B, site_id='site-b-only')], [b_second['session_id']])
        self.assertEqual(len(store.list_sessions(TENANT_A, status='open')), 2)
        self.assertEqual(
            store.list_sessions(TENANT_A, status='approved'), [])
        for bad_status in ('pending', 'OPEN', '', 1, None):
            if bad_status is None:
                continue
            with self.assertRaises(pst.StocktakeValidationError):
                store.list_sessions(TENANT_A, status=bad_status)
        self.assertEqual(store.list_sessions(TENANT_A, limit=1),
                         [store.get_session(TENANT_A, a_second['session_id'])])
        self.assertEqual(
            store.list_sessions(TENANT_A, limit=1, offset=1),
            [store.get_session(TENANT_A, a_first['session_id'])])
        self.assertEqual(
            store.list_sessions(TENANT_A, limit=0),
            [store.get_session(TENANT_A, a_second['session_id'])])
        self.assertEqual(store.list_sessions(TENANT_A, offset=999), [])

        # Same session id exists independently under each tenant; A and B
        # submit/approve their own records with different values and actors.
        a_submitted = store.submit_session(
            TENANT_A, a_first['session_id'], physical_litres=950,
            submitted_by=ACTOR, at='2026-08-01T09:10:00Z')
        self.assertEqual(store.get_session(TENANT_B, b_first['session_id']),
                         b_first)
        b_submitted = store.submit_session(
            TENANT_B, b_first['session_id'], physical_litres=1980,
            submitted_by=ACTOR_B, at='2026-08-01T09:11:00Z')
        b_approved = store.approve_session(
            TENANT_B, b_first['session_id'], approver=ACTOR,
            at='2026-08-01T09:12:00Z')
        self.assertEqual(store.get_session(TENANT_A, a_first['session_id']),
                         a_submitted)
        a_approved = store.approve_session(
            TENANT_A, a_first['session_id'], approver=ACTOR_B,
            at='2026-08-01T09:13:00Z')
        self.assertEqual(a_approved['variance_litres'], -50.0)
        self.assertEqual(a_approved['variance_percent'], -5.0)
        self.assertEqual(b_approved['variance_litres'], -20.0)
        self.assertEqual(b_approved['variance_percent'], -1.0)
        self.assertEqual(store.get_session(TENANT_B, b_first['session_id']),
                         b_approved)
        self.assertEqual(
            [item['session_id'] for item in store.list_sessions(
                TENANT_A, status='approved')], [a_first['session_id']])
        self.assertEqual(
            [item['session_id'] for item in store.list_sessions(
                TENANT_A, status='open')], [a_second['session_id']])

        missing_id = 'stk_' + 'f' * 24
        self.assertEqual(store.get_session(TENANT_A, missing_id), None)
        self.assertEqual(store.get_session(TENANT_A, b_second['session_id']),
                         None)
        self.assertEqual(store.get_session(TENANT_B, a_second['session_id']),
                         None)

        # Foreign and missing ids are generic identical not-found, no writes.
        for tenant, target in ((TENANT_A, b_second['session_id']),
                               (TENANT_A, missing_id),
                               (TENANT_B, a_second['session_id'])):
            with self.subTest(tenant=tenant, target=target):
                before_a = store.list_sessions(TENANT_A)
                before_b = store.list_sessions(TENANT_B)
                history_a = store.list_history(TENANT_A)
                history_b = store.list_history(TENANT_B)
                with self.assertRaises(pst.StocktakeNotFoundError) as caught:
                    store.submit_session(
                        tenant, target, physical_litres=1,
                        submitted_by=ACTOR)
                self.assertEqual(str(caught.exception),
                                 'Stocktake session not found')
                self.assertEqual(caught.exception.status, 404)
                self.assertEqual(caught.exception.code, 'stocktake_not_found')
                with self.assertRaises(pst.StocktakeNotFoundError):
                    store.approve_session(tenant, target, approver=ACTOR_B)
                with self.assertRaises(pst.StocktakeNotFoundError):
                    store.reject_session(
                        tenant, target, approver=ACTOR_B,
                        reason='No apply')
                self.assertEqual(store.list_sessions(TENANT_A), before_a)
                self.assertEqual(store.list_sessions(TENANT_B), before_b)
                self.assertEqual(store.list_history(TENANT_A), history_a)
                self.assertEqual(store.list_history(TENANT_B), history_b)

        # History is isolated even when session ids are identical and event ids
        # are global.
        events_a = store.list_history(TENANT_A)
        events_b = store.list_history(TENANT_B)
        self.assertEqual(len(events_a), 4)
        self.assertEqual(len(events_b), 4)
        shared_a = store.list_history(
            TENANT_A, session_id=b_first['session_id'])
        shared_b = store.list_history(
            TENANT_B, session_id=b_first['session_id'])
        self.assertTrue(all(e['tenant_id'] == TENANT_A for e in shared_a))
        self.assertTrue(all(e['tenant_id'] == TENANT_B for e in shared_b))
        self.assertEqual(len(shared_a), 3)
        self.assertEqual(len(shared_b), 3)
        self.assertEqual(store.list_history(
            TENANT_A, session_id=b_second['session_id']), [])
        self.assertIsNone(store.get_history(
            TENANT_A, events_b[-1]['event_id']))
        self.assertIsNone(store.get_history(
            TENANT_B, events_a[-1]['event_id']))
        self.assertEqual(store.list_history(TENANT_A, limit=1), events_a[:1])
        self.assertEqual(store.list_history(TENANT_A, limit=1, offset=1),
                         events_a[1:2])
        self.assertEqual(store.list_history(TENANT_A, limit=0), events_a[:1])
        self.assertEqual(store.list_history(TENANT_A, offset=999), [])
        self.assertEqual(store.list_audit(TENANT_A), events_a)
        self.assertEqual(store.get_history(TENANT_A, events_a[0]['event_id']),
                         events_a[0])
        self.assertIsNone(store.get_history(TENANT_A, 999999))
        for bad_event_id in (0, -1, True, '1', 1.0, None):
            with self.assertRaises(pst.StocktakeValidationError):
                store.get_history(TENANT_A, bad_event_id)
        for bad_session_id in ('bad', '', ' stk_' + 'a' * 24,
                               'stk_' + 'G' * 24, 123, SECRET_TEXT):
            with self.assertRaises(pst.StocktakeValidationError) as caught:
                store.get_session(TENANT_A, bad_session_id)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_history_persistence_reopen_triggers_and_event_queries(self):
        opened = self.open_s(site='site-history', created_by=ACTOR)
        submitted = self.submit_s(
            opened['session_id'], physical=95000, submitted_by=ACTOR,
            at='2026-08-01T10:00:00Z')
        approved = self.store.approve_session(
            TENANT_A, opened['session_id'], approver=ACTOR_B,
            reason='Synthetic persisted approval',
            at='2026-08-01T11:00:00Z')
        history = self.store.list_history(TENANT_A)
        self.assertEqual([e['action'] for e in history],
                         ['opened', 'submitted', 'approved'])
        self.assertEqual(history[0]['detail'], {'after': self.snapshot(opened)})
        self.assertEqual(history[1]['detail'], {
            'before': self.snapshot(opened),
            'after': self.snapshot(submitted),
            'revision': 2,
        })
        self.assertEqual(history[2]['detail'], {
            'before': self.snapshot(submitted),
            'after': self.snapshot(approved),
            'reason': 'Synthetic persisted approval',
            'revision': 3,
        })
        self.assertEqual(self.store.list_history(
            TENANT_A, session_id=opened['session_id']), history)
        self.assertEqual(self.store.list_audit(
            TENANT_A, session_id=opened['session_id']), history)
        self.assertEqual(self.store.list_history(TENANT_A, limit=2), history[:2])
        self.assertEqual(self.store.list_history(TENANT_A, limit=2, offset=2),
                         history[2:])
        self.assertEqual(self.store.list_history(TENANT_A, limit=0), history[:1])
        self.assertEqual(self.store.list_history(TENANT_A, offset=99), [])
        self.assertEqual(
            self.store.get_history(TENANT_A, history[-1]['event_id']),
            history[-1])
        self.assertEqual(
            self.store.get_history(TENANT_B, history[-1]['event_id']), None)
        self.assertIsNone(self.store.get_history(TENANT_A, 999999))
        self.store.close()

        reopened = pst.PilotStocktakeStore(
            self.path, now=lambda: datetime(2026, 8, 1, 13, 0, tzinfo=UTC))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_session(TENANT_A, opened['session_id']),
                         approved)
        self.assertEqual(reopened.list_sessions(TENANT_A), [approved])
        self.assertEqual(reopened.list_history(TENANT_A), history)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        # Additional open/submitted rows for trigger isolation checks.
        open_row = reopened.open_session(
            TENANT_A, site_id='site-trigger-open', recorded_litres=1000,
            tolerance_percent=1.0, created_by=ACTOR,
            at='2026-08-01T12:00:00Z')
        submitted_row = reopened.open_session(
            TENANT_A, site_id='site-trigger-submitted', recorded_litres=1000,
            tolerance_percent=1.0, created_by=ACTOR,
            at='2026-08-01T12:01:00Z')
        submitted_row = reopened.submit_session(
            TENANT_A, submitted_row['session_id'], physical_litres=990,
            submitted_by=ACTOR, at='2026-08-01T12:02:00Z')
        state_before = reopened.list_sessions(TENANT_A)
        history_before = reopened.list_history(TENANT_A)

        # SQLite triggers retain sessions, protect immutable/state fields and
        # keep history append-only.
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pst.SESSIONS_TABLE}')
            for column, value in (
                ('tenant_id', 'tampered'),
                ('session_id', 'stk_' + 'e' * 24),
                ('site_id', 'tampered-site'),
                ('recorded_litres', 1.0),
                ('tolerance_percent', 99.0),
                ('created_by', 'tampered'),
                ('created_at', 1.0),
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(
                        f'UPDATE {pst.SESSIONS_TABLE} SET {column}=? '
                        'WHERE tenant_id=? AND session_id=?',
                        (value, TENANT_A, opened['session_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pst.SESSIONS_TABLE} SET revision=1 '
                    'WHERE tenant_id=? AND session_id=?',
                    (TENANT_A, open_row['session_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pst.SESSIONS_TABLE} SET status=? '
                    'WHERE tenant_id=? AND session_id=?',
                    ('approved', TENANT_A, open_row['session_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pst.SESSIONS_TABLE} SET physical_litres=? '
                    'WHERE tenant_id=? AND session_id=?',
                    (123.0, TENANT_A, submitted_row['session_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pst.SESSIONS_TABLE} SET decision_reason=? '
                    'WHERE tenant_id=? AND session_id=?',
                    ('tampered', TENANT_A, opened['session_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pst.HISTORY_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pst.HISTORY_TABLE}')
        self.assertEqual(reopened.list_sessions(TENANT_A), state_before)
        self.assertEqual(reopened.list_history(TENANT_A), history_before)

    def test_no_external_calls_determinism_memory_generator_collision_errors(self):
        marker = Path(self.tmp.name) / 'synthetic-stocktake-target.txt'
        marker.write_text('SYNTHETIC-A361-NO-EXTERNAL-CALLS', encoding='utf-8')
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch('smtplib.SMTP',
                   side_effect=AssertionError('no smtp')):
            opened = self.open_s(
                site='site-secure', created_by=ACTOR,
                recorded=50000, tolerance=2.0)
            submitted = self.submit_s(
                opened['session_id'], physical=51000, submitted_by=ACTOR,
                at='2026-08-01T09:30:00Z')
            approved = self.store.approve_session(
                TENANT_A, opened['session_id'], approver=ACTOR_B,
                at='2026-08-01T10:00:00Z')
            self.assertEqual(submitted['status'], 'submitted')
            self.assertEqual(approved['status'], 'approved')
            for record in (opened, submitted, approved):
                self.assertFalse(record['fuel_movement_performed'])
                self.assertEqual(record['external_calls'], 0)
                blob = json.dumps(record, allow_nan=False)
                self.assertNotIn(SECRET_MARKER, blob)
                self.assertNotIn(self.tmp.name, blob)
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A361-NO-EXTERNAL-CALLS')

        # Identical deterministic records/events from identical inputs/clocks.
        def fixed_id(prefix):
            return prefix + '9' * 24

        with pst.PilotStocktakeStore(
                ':memory:', now=lambda: date(2026, 8, 1),
                id_generator=fixed_id) as one, \
             pst.PilotStocktakeStore(
                ':memory:', now=lambda: date(2026, 8, 1),
                id_generator=fixed_id) as two:
            a = one.open_session(
                TENANT_A, site_id='site-det', recorded_litres=1000,
                tolerance_percent=1.0, created_by=ACTOR)
            b = two.open_session(
                TENANT_A, site_id='site-det', recorded_litres=1000,
                tolerance_percent=1.0, created_by=ACTOR)
            self.assertEqual(a, b)
            self.assertEqual(a['session_id'], 'stk_' + '9' * 24)
            self.assertEqual(a['created_at'], '2026-08-01T00:00:00+00:00')
            a2 = one.submit_session(
                TENANT_A, a['session_id'], physical_litres=1010,
                submitted_by=ACTOR, at='2026-08-01T00:10:00Z')
            b2 = two.submit_session(
                TENANT_A, b['session_id'], physical_litres=1010,
                submitted_by=ACTOR, at='2026-08-01T00:10:00Z')
            self.assertEqual(a2, b2)
            a3 = one.approve_session(
                TENANT_A, a['session_id'], approver=ACTOR_B,
                at='2026-08-01T00:20:00Z')
            b3 = two.approve_session(
                TENANT_A, b['session_id'], approver=ACTOR_B,
                at='2026-08-01T00:20:00Z')
            self.assertEqual(a3, b3)
            self.assertEqual(one.list_history(TENANT_A),
                             two.list_history(TENANT_A))
        with self.assertRaises(pst.StocktakeStorageError):
            one.get_session(TENANT_A, a['session_id'])

        # Generator collision exhausts retries with no second row/history.
        collision = pst.PilotStocktakeStore(
            ':memory:', now=lambda: datetime(2026, 8, 1, tzinfo=UTC),
            id_generator=lambda prefix: prefix + 'a' * 24)
        self.addCleanup(collision.close)
        collision.open_session(
            TENANT_A, site_id='site-collision-one', recorded_litres=1000,
            created_by=ACTOR)
        with self.assertRaises(pst.StocktakeStorageError) as caught:
            collision.open_session(
                TENANT_A, site_id='site-collision-two', recorded_litres=2000,
                created_by=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Could not allocate stocktake session id')
        self.assertEqual(len(collision.list_sessions(TENANT_A)), 1)
        self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        # Secret-free errors never echo markers/input values/storage paths.
        created = self.open_s(site='site-error-probe')
        bad_calls = [
            lambda: self.open_s(site=SECRET_TEXT),
            lambda: self.open_s(created_by=SECRET_TEXT),
            lambda: self.open_s(recorded=SECRET_TEXT),
            lambda: self.open_s(tolerance=SECRET_TEXT),
            lambda: self.open_s(site='site-error-probe',
                                at=SECRET_TEXT),
            lambda: self.submit_s(
                created['session_id'], physical=SECRET_TEXT,
                submitted_by=ACTOR_B),
            lambda: self.submit_s(
                created['session_id'], physical=1000,
                submitted_by=SECRET_TEXT),
            lambda: self.submit_s(
                created['session_id'], physical=1000,
                submitted_by=ACTOR_B, at=SECRET_TEXT),
            lambda: self.store.approve_session(
                TENANT_A, created['session_id'], approver=SECRET_TEXT),
            lambda: self.store.approve_session(
                TENANT_A, created['session_id'], approver=ACTOR_B,
                reason=SECRET_TEXT),
            lambda: self.store.reject_session(
                TENANT_A, created['session_id'], approver=ACTOR_B,
                reason=SECRET_TEXT),
            lambda: self.store.reject_session(
                TENANT_A, created['session_id'], approver=SECRET_TEXT,
                reason='Synthetic reason'),
            lambda: self.store.get_session(TENANT_A, SECRET_TEXT),
            lambda: self.store.list_history(TENANT_A, session_id=SECRET_TEXT),
        ]
        for index, action in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(pst.StocktakeValidationError) as caught:
                    action()
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertNotIn(self.tmp.name, str(caught.exception))
        for bad_clock_value in (None, True, 'not-a-date',
                                datetime(2026, 8, 1), float('nan')):
            if bad_clock_value is None:
                continue
            store = pst.PilotStocktakeStore(
                ':memory:', now=lambda: bad_clock_value)
            self.addCleanup(store.close)
            with self.assertRaises(pst.StocktakeValidationError) as caught:
                store.open_session(
                    TENANT_A, site_id=SITE, recorded_litres=1000,
                    created_by=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(pst.STOCKTAKE_STATUSES,
                         ('open', 'submitted', 'approved', 'rejected'))
        self.assertEqual(pst.HISTORY_ACTIONS,
                         ('opened', 'submitted', 'approved', 'rejected'))


if __name__ == '__main__':
    unittest.main()
