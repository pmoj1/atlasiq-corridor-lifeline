"""A385 focused synthetic tests: pilot fatigue and rest period registry.

Disposable SQLite, injected clocks, deterministic ids, synthetic opaque driver/
operator labels and caller-supplied values only; no real telematics, GPS,
person/contact/price data, network, email, provider, deployment or external
calls. Covers duty/rest period start/end validation with injected clock,
same-driver half-open overlap rejection, caller-supplied threshold-only
compliance flag math (never legal/regulatory certification), history queries,
strict tenant isolation, append-only audit/triggers and secret-free errors for
``corridor_lifeline/pilot_fatigue_records.py``.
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

from corridor_lifeline import pilot_fatigue_records as pfr

UTC = timezone.utc
TENANT_A = 'ten_a385'
TENANT_B = 'ten_b385'
ACTOR = 'synthetic-a385-operator@example.invalid'
ACTOR_B = 'synthetic-a385-supervisor@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A385-SECRET-MARKER-1e6c'
SECRET_TEXT = f'password={SECRET_MARKER}'
DRIVER = 'Operator-7'
DEFAULT_THRESHOLDS = {'max_duty_hours': 12.0, 'min_rest_hours': 8.0}
_DEFAULT = object()


class PilotFatigueRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'fatigue-records.sqlite3'
        self.counter = [0]

        def next_id(prefix):
            self.counter[0] += 1
            return prefix + format(self.counter[0], '024x')

        self.clock = [datetime(2026, 10, 1, 8, 0, tzinfo=UTC)]
        self.store = pfr.PilotFatigueRecordRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id)
        self.addCleanup(self.store.close)

    def record(self, tenant=TENANT_A, driver=DRIVER, *, kind='duty',
               start='2026-10-01T08:00:00Z', end='2026-10-01T16:00:00Z',
               thresholds=_DEFAULT, actor=ACTOR, at=None):
        if thresholds is _DEFAULT:
            thresholds = dict(DEFAULT_THRESHOLDS)
        return self.store.record_period(
            tenant, driver, period_kind=kind, start_at=start, end_at=end,
            thresholds=thresholds, actor=actor, at=at)

    @staticmethod
    def snapshot(record):
        return record

    def test_evaluate_rest_compliance_pure_and_validation(self):
        duty_ok = pfr.evaluate_rest_compliance(
            'duty', 8, dict(DEFAULT_THRESHOLDS))
        self.assertEqual(duty_ok, {
            'period_kind': 'duty',
            'duration_hours': 8.0,
            'thresholds': {'max_duty_hours': 12.0, 'min_rest_hours': 8.0},
            'duty_over_max': False,
            'rest_below_min': False,
            'duty_compliant': True,
            'rest_compliant': None,
            'breach_flags': [],
            'breach_count': 0,
            'any_breach': False,
        })
        duty_equal = pfr.evaluate_rest_compliance(
            'duty', 12, {'max_duty_hours': 12})
        self.assertFalse(duty_equal['duty_over_max'])
        self.assertTrue(duty_equal['duty_compliant'])
        self.assertEqual(duty_equal['thresholds'], {'max_duty_hours': 12.0})
        duty_over = pfr.evaluate_rest_compliance(
            'duty', 12.000001, {'max_duty_hours': 12})
        self.assertTrue(duty_over['duty_over_max'])
        self.assertFalse(duty_over['duty_compliant'])
        self.assertEqual(duty_over['breach_flags'], ['duty_over_max_hours'])
        self.assertEqual(duty_over['breach_count'], 1)
        self.assertTrue(duty_over['any_breach'])
        duty_no_threshold = pfr.evaluate_rest_compliance(
            'duty', 20, {'min_rest_hours': 8})
        self.assertFalse(duty_no_threshold['duty_over_max'])
        self.assertIsNone(duty_no_threshold['duty_compliant'])
        self.assertFalse(duty_no_threshold['rest_below_min'])
        self.assertIsNone(duty_no_threshold['rest_compliant'])
        self.assertEqual(duty_no_threshold['breach_flags'], [])
        self.assertFalse(duty_no_threshold['any_breach'])
        rest_equal = pfr.evaluate_rest_compliance(
            'rest', 8, {'min_rest_hours': 8})
        self.assertFalse(rest_equal['rest_below_min'])
        self.assertTrue(rest_equal['rest_compliant'])
        self.assertIsNone(rest_equal['duty_compliant'])
        self.assertFalse(rest_equal['any_breach'])
        rest_below = pfr.evaluate_rest_compliance(
            'rest', 7.999999, {'min_rest_hours': 8})
        self.assertTrue(rest_below['rest_below_min'])
        self.assertFalse(rest_below['rest_compliant'])
        self.assertEqual(rest_below['breach_flags'], ['rest_below_min_hours'])
        self.assertEqual(rest_below['breach_count'], 1)
        self.assertTrue(rest_below['any_breach'])
        rest_no_threshold = pfr.evaluate_rest_compliance(
            'rest', 1, dict(DEFAULT_THRESHOLDS))
        self.assertFalse(rest_no_threshold['duty_over_max'])
        self.assertIsNone(rest_no_threshold['duty_compliant'])
        self.assertTrue(rest_no_threshold['rest_below_min'])
        self.assertFalse(rest_no_threshold['rest_compliant'])
        self.assertEqual(rest_no_threshold['breach_flags'],
                         ['rest_below_min_hours'])
        original = {'min_rest_hours': 8, 'max_duty_hours': 12}
        pfr.evaluate_rest_compliance('duty', 8, original)
        self.assertEqual(list(original), ['min_rest_hours', 'max_duty_hours'])

        invalid_cases = [
            ('', 8, {'max_duty_hours': 12}),
            ('work', 8, {'max_duty_hours': 12}),
            (None, 8, {'max_duty_hours': 12}),
            (123, 8, {'max_duty_hours': 12}),
            (SECRET_TEXT, 8, {'max_duty_hours': 12}),
            ('duty', 0, {'max_duty_hours': 12}),
            ('duty', -1, {'max_duty_hours': 12}),
            ('duty', True, {'max_duty_hours': 12}),
            ('duty', '8', {'max_duty_hours': 12}),
            ('duty', None, {'max_duty_hours': 12}),
            ('duty', float('nan'), {'max_duty_hours': 12}),
            ('duty', float('inf'), {'max_duty_hours': 12}),
            ('duty', 10 ** 400, {'max_duty_hours': 12}),
            ('duty', 169, {'max_duty_hours': 12}),
            ('duty', SECRET_TEXT, {'max_duty_hours': 12}),
            ('duty', 8, None),
            ('duty', 8, 'thresholds'),
            ('duty', 8, []),
            ('duty', 8, {}),
            ('duty', 8, {'unknown': 1}),
            ('duty', 8, {'max_duty_hours': -1}),
            ('duty', 8, {'max_duty_hours': 168.1}),
            ('duty', 8, {'max_duty_hours': True}),
            ('duty', 8, {'max_duty_hours': '12'}),
            ('duty', 8, {'max_duty_hours': float('nan')}),
            ('duty', 8, {'min_rest_hours': float('inf')}),
            ('duty', 8, {'max_duty_hours': SECRET_TEXT}),
            ('duty', 8, {'bad_' + SECRET_MARKER: 1}),
        ]
        for kind, duration, thresholds in invalid_cases:
            with self.subTest(kind=kind, duration=duration,
                              thresholds=thresholds):
                with self.assertRaises(pfr.FatigueValidationError) as caught:
                    pfr.evaluate_rest_compliance(kind, duration, thresholds)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_record_periods_bounds_overlap_and_validation(self):
        duty = self.record(
            driver='  Operator-7  ', kind='duty',
            start='2026-10-01T08:00:00Z', end='2026-10-01T16:00:00Z',
            actor='  synthetic-a385-operator@example.invalid  ')
        self.assertEqual(duty['period_id'], 'fat_' + '0' * 23 + '1')
        self.assertEqual(duty['tenant_id'], TENANT_A)
        self.assertEqual(duty['driver_label'], 'Operator-7')
        self.assertEqual(duty['period_kind'], 'duty')
        self.assertEqual(duty['start_at'], '2026-10-01T08:00:00+00:00')
        self.assertEqual(duty['end_at'], '2026-10-01T16:00:00+00:00')
        self.assertEqual(duty['duration_hours'], 8.0)
        self.assertEqual(duty['recorded_at'], '2026-10-01T08:00:00+00:00')
        self.assertEqual(duty['recorded_by'], ACTOR)
        self.assertEqual(duty['thresholds'], {
            'max_duty_hours': 12.0, 'min_rest_hours': 8.0})
        self.assertFalse(duty['duty_over_max'])
        self.assertFalse(duty['rest_below_min'])
        self.assertTrue(duty['duty_compliant'])
        self.assertIsNone(duty['rest_compliant'])
        self.assertEqual(duty['breach_flags'], [])
        self.assertEqual(duty['breach_count'], 0)
        self.assertFalse(duty['any_breach'])
        self.assertTrue(duty['caller_supplied_only'])
        self.assertFalse(duty['legal_regulatory_compliance_claimed'])
        self.assertFalse(duty['telematics_data_used'])
        self.assertEqual(duty['external_calls'], 0)
        self.assertEqual(set(duty), {
            'period_id', 'tenant_id', 'driver_label', 'period_kind',
            'start_at', 'end_at', 'duration_hours', 'recorded_at',
            'recorded_by', 'thresholds', 'duty_over_max', 'rest_below_min',
            'duty_compliant', 'rest_compliant', 'breach_flags',
            'breach_count', 'any_breach', 'caller_supplied_only',
            'legal_regulatory_compliance_claimed', 'telematics_data_used',
            'external_calls',
        })
        self.assertEqual(self.store.get_period(TENANT_A, duty['period_id']),
                         duty)
        self.assertEqual(self.store.list_periods(TENANT_A), [duty])
        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['event_id'], 1)
        self.assertEqual(events[0]['tenant_id'], TENANT_A)
        self.assertEqual(events[0]['period_id'], duty['period_id'])
        self.assertEqual(events[0]['driver_label'], 'Operator-7')
        self.assertEqual(events[0]['action'], 'period_recorded')
        self.assertEqual(events[0]['actor'], ACTOR)
        self.assertEqual(events[0]['at'], '2026-10-01T08:00:00+00:00')
        self.assertEqual(events[0]['detail'], {'after': duty})
        self.assertEqual(self.store.list_history(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        rest = self.record(
            kind='rest', start='2026-10-01T16:00:00Z',
            end='2026-10-02T00:00:00Z', actor=ACTOR_B,
            at='2026-10-01T16:00:00Z')
        self.assertEqual(rest['period_id'], 'fat_' + '0' * 23 + '2')
        self.assertEqual(rest['period_kind'], 'rest')
        self.assertEqual(rest['duration_hours'], 8.0)
        self.assertEqual(rest['recorded_at'], '2026-10-01T16:00:00+00:00')
        self.assertEqual(rest['recorded_by'], ACTOR_B)
        self.assertFalse(rest['duty_over_max'])
        self.assertFalse(rest['rest_below_min'])
        self.assertIsNone(rest['duty_compliant'])
        self.assertTrue(rest['rest_compliant'])
        self.assertFalse(rest['any_breach'])
        self.assertEqual(self.store.list_periods(TENANT_A), [duty, rest])

        baseline = self.store.list_periods(TENANT_A)
        baseline_events = self.store.list_events(TENANT_A)
        for start, end in (
            ('2026-10-01T15:00:00Z', '2026-10-01T17:00:00Z'),
            ('2026-10-01T08:00:00Z', '2026-10-01T16:00:00Z'),
            ('2026-10-01T07:00:00Z', '2026-10-01T09:00:00Z'),
            ('2026-10-01T07:00:00Z', '2026-10-02T01:00:00Z'),
            ('2026-10-01T16:00:00Z', '2026-10-01T17:00:00Z'),
            ('2026-10-01T23:00:00Z', '2026-10-02T01:00:00Z'),
        ):
            with self.subTest(start=start, end=end):
                with self.assertRaises(pfr.FatigueOverlapError) as caught:
                    self.record(
                        driver='  operator-7  ', kind='duty',
                        start=start, end=end)
                self.assertEqual(
                    str(caught.exception),
                    'Period overlaps an existing period for this driver')
                self.assertEqual(caught.exception.status, 409)
                self.assertEqual(caught.exception.code,
                                 'fatigue_period_overlap')
        self.assertEqual(self.store.list_periods(TENANT_A), baseline)
        self.assertEqual(self.store.list_events(TENANT_A), baseline_events)

        # Different driver/tenant may use the same overlapping period.
        other_driver = self.record(
            driver='Operator-8', kind='duty',
            start='2026-10-01T08:00:00Z', end='2026-10-01T16:00:00Z')
        self.assertEqual(other_driver['driver_label'], 'Operator-8')
        other_tenant = self.record(
            tenant=TENANT_B, driver='Operator-7', kind='duty',
            start='2026-10-01T08:00:00Z', end='2026-10-01T16:00:00Z')
        self.assertEqual(other_tenant['tenant_id'], TENANT_B)
        self.assertEqual(other_tenant['period_id'],
                         'fat_' + format(10, '024x'))

        # start_at omitted defaults to injected clock/explicit at.
        default_start = self.record(
            driver='Operator-9', kind='duty', start=None,
            end='2026-10-01T11:00:00Z', at='2026-10-01T10:00:00Z')
        self.assertEqual(default_start['start_at'],
                         '2026-10-01T10:00:00+00:00')
        self.assertEqual(default_start['recorded_at'],
                         '2026-10-01T10:00:00+00:00')
        self.assertEqual(default_start['duration_hours'], 1.0)
        epoch_record = self.record(
            driver='Operator-10', kind='rest',
            start=datetime(2026, 10, 1, 10, 0, tzinfo=UTC).timestamp(),
            end='2026-10-01T18:00:00+00:00')
        self.assertEqual(epoch_record['duration_hours'], 8.0)
        self.assertTrue(epoch_record['rest_compliant'])

        baseline = self.store.list_periods(TENANT_A)
        baseline_events = self.store.list_events(TENANT_A)
        bad_periods = [
            ('duty', '2026-10-01T16:00:00Z', '2026-10-01T16:00:00Z'),
            ('duty', '2026-10-01T16:00:00Z', '2026-10-01T15:59:59Z'),
            ('duty', '2026-10-01T16:00:00Z', '2026-10-01T16:00:30Z'),
            ('duty', '2026-10-01T16:00:00Z', '2026-10-09T16:00:00Z'),
        ]
        for kind, start, end in bad_periods:
            with self.subTest(kind=kind, start=start, end=end):
                with self.assertRaises(pfr.FatigueValidationError) as caught:
                    self.record(
                        driver='Operator-Errors', kind=kind, start=start,
                        end=end)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_kind in ('', 'work', None, 123, SECRET_TEXT):
            with self.subTest(kind=bad_kind):
                with self.assertRaises(pfr.FatigueValidationError) as caught:
                    self.record(driver='Operator-Errors', kind=bad_kind)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_label in ('', '   ', None, 123, 'd' * 161, 'bad\nlabel',
                          SECRET_TEXT):
            with self.subTest(driver=bad_label):
                with self.assertRaises(pfr.FatigueValidationError) as caught:
                    self.record(driver=bad_label)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_thresholds in (None, [], 'bad', {}, {'unknown': 1},
                               {'max_duty_hours': -1},
                               {'max_duty_hours': 168.1},
                               {'min_rest_hours': SECRET_TEXT}):
            with self.subTest(thresholds=bad_thresholds):
                with self.assertRaises(pfr.FatigueValidationError) as caught:
                    self.record(driver='Operator-Errors',
                                thresholds=bad_thresholds)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                          SECRET_TEXT):
            with self.subTest(actor=bad_actor):
                with self.assertRaises(pfr.FatigueValidationError) as caught:
                    self.record(driver='Operator-Errors', actor=bad_actor)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_time in ('bad', datetime(2026, 10, 1), float('nan'), True,
                         SECRET_TEXT):
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                self.record(driver='Operator-Errors', start=bad_time)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                self.record(driver='Operator-Errors', end=bad_time)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                self.record(driver='Operator-Errors', at=bad_time)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(TypeError):
            self.store.record_period(
                TENANT_A, 'Operator-Contact', period_kind='duty',
                end_at='2026-10-01T16:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), email='x@example.invalid')
        with self.assertRaises(TypeError):
            self.store.record_period(
                TENANT_A, 'Operator-Price', period_kind='duty',
                end_at='2026-10-01T16:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), price=10)
        self.assertEqual(self.store.list_periods(TENANT_A), baseline)
        self.assertEqual(self.store.list_events(TENANT_A), baseline_events)

    def test_history_queries_filters_pagination_and_aliases(self):
        d1 = self.record(
            driver='Operator A', kind='duty',
            start='2026-10-01T08:00:00Z', end='2026-10-01T16:00:00Z')
        d2 = self.record(
            driver='Operator A', kind='rest',
            start='2026-10-01T16:00:00Z', end='2026-10-01T22:00:00Z')
        d3 = self.record(
            driver='Operator B', kind='duty',
            start='2026-10-01T06:00:00Z', end='2026-10-01T20:00:00Z')
        d4 = self.record(
            driver='Operator B', kind='rest',
            start='2026-10-01T20:00:00Z', end='2026-10-02T06:00:00Z')
        d5 = self.record(
            driver='Operator C', kind='rest',
            start='2026-10-02T00:00:00Z', end='2026-10-02T09:00:00Z',
            thresholds={'max_duty_hours': 12})
        d6 = self.record(
            driver='Operator C', kind='duty',
            start='2026-10-02T09:00:00Z', end='2026-10-02T17:00:00Z',
            thresholds={'min_rest_hours': 8})
        d7 = self.record(
            driver='Operator D', kind='rest',
            start='2026-10-01T10:00:00Z', end='2026-10-01T18:00:00Z',
            thresholds={'min_rest_hours': 8})
        d8 = self.record(
            driver='Operator E', kind='duty',
            start='2026-10-01T10:00:00Z', end='2026-10-01T22:00:00Z',
            thresholds={'max_duty_hours': 12})
        self.assertTrue(d2['rest_below_min'])
        self.assertFalse(d2['rest_compliant'])
        self.assertEqual(d2['breach_flags'], ['rest_below_min_hours'])
        self.assertTrue(d3['duty_over_max'])
        self.assertFalse(d3['duty_compliant'])
        self.assertEqual(d3['breach_flags'], ['duty_over_max_hours'])
        self.assertFalse(d4['any_breach'])
        self.assertIsNone(d5['rest_compliant'])
        self.assertFalse(d5['any_breach'])
        self.assertIsNone(d6['duty_compliant'])
        self.assertFalse(d6['any_breach'])
        self.assertTrue(d7['rest_compliant'])
        self.assertTrue(d8['duty_compliant'])

        def ids(records):
            return [item['period_id'] for item in records]

        all_periods = self.store.list_periods(TENANT_A)
        self.assertEqual(ids(all_periods),
                         ids([d3, d1, d7, d8, d2, d4, d5, d6]))
        self.assertEqual(
            ids(self.store.list_periods(
                TENANT_A, driver_label='  operator   a  ')), ids([d1, d2]))
        self.assertEqual(
            ids(self.store.list_periods(TENANT_A, period_kind='rest')),
            ids([d7, d2, d4, d5]))
        self.assertEqual(
            ids(self.store.list_periods(TENANT_A, period_kind='duty')),
            ids([d3, d1, d8, d6]))
        self.assertEqual(
            ids(self.store.list_periods(TENANT_A, breached_only=True)),
            ids([d3, d2]))
        self.assertEqual(
            ids(self.store.list_periods(TENANT_A, breached_only=False)),
            ids([d1, d7, d8, d4, d5, d6]))
        self.assertEqual(
            ids(self.store.list_periods(
                TENANT_A, driver_label='Operator A', breached_only=True)),
            [d2['period_id']])
        self.assertEqual(
            ids(self.store.list_periods(
                TENANT_A, driver_label='Operator C', breached_only=False)),
            ids([d5, d6]))
        self.assertEqual(
            ids(self.store.list_periods(
                TENANT_A, driver_label='Operator B', period_kind='rest')),
            [d4['period_id']])
        self.assertEqual(
            ids(self.store.list_periods(TENANT_A, limit=2)), ids([d3, d1]))
        self.assertEqual(
            ids(self.store.list_periods(TENANT_A, limit=2, offset=1)),
            ids([d1, d7]))
        self.assertEqual(
            ids(self.store.list_periods(TENANT_A, limit=1, offset=7)),
            [d6['period_id']])
        for kwargs in (
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
            {'driver_label': ''}, {'driver_label': SECRET_TEXT},
            {'period_kind': 'work'}, {'period_kind': SECRET_TEXT},
            {'breached_only': 'yes'}, {'breached_only': 1},
        ):
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                self.store.list_periods(TENANT_A, **kwargs)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        breaches = self.store.breach_history(TENANT_A)
        self.assertEqual(ids(breaches), ids([d3, d2]))
        self.assertTrue(all(item['any_breach'] for item in breaches))
        self.assertEqual(
            ids(self.store.breach_history(
                TENANT_A, driver_label='Operator A')), [d2['period_id']])
        self.assertEqual(
            ids(self.store.breach_history(
                TENANT_A, driver_label='Operator B')), [d3['period_id']])
        self.assertEqual(
            self.store.breach_history(TENANT_A, driver_label='Operator D'), [])
        self.assertEqual(
            ids(self.store.breach_history(TENANT_A, limit=1)),
            [d3['period_id']])
        self.assertEqual(
            ids(self.store.breach_history(TENANT_A, limit=1, offset=1)),
            [d2['period_id']])
        for kwargs in ({'limit': 0}, {'limit': 501}, {'offset': -1},
                       {'offset': 100001}, {'driver_label': ''},
                       {'driver_label': SECRET_TEXT}):
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                self.store.breach_history(TENANT_A, **kwargs)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 8)
        self.assertEqual([event['event_id'] for event in events],
                         list(range(1, 9)))
        self.assertEqual([event['period_id'] for event in events],
                         ids([d1, d2, d3, d4, d5, d6, d7, d8]))
        self.assertEqual(
            [event['period_id'] for event in self.store.list_events(
                TENANT_A, driver_label=' operator a ')],
            ids([d1, d2]))
        self.assertEqual(
            [event['period_id'] for event in self.store.list_events(
                TENANT_A, period_id=d3['period_id'])], [d3['period_id']])
        self.assertEqual(
            [event['period_id'] for event in self.store.list_events(
                TENANT_A, action='period_recorded')],
            ids([d1, d2, d3, d4, d5, d6, d7, d8]))
        self.assertEqual(len(self.store.list_events(TENANT_A, action=None)), 8)
        self.assertEqual(
            [event['event_id'] for event in self.store.list_events(
                TENANT_A, limit=2, offset=2)], [3, 4])
        self.assertEqual(self.store.list_events(TENANT_A, limit=1, offset=8), [])
        self.assertEqual(self.store.list_history(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)
        self.assertEqual(
            self.store.list_events(TENANT_A, period_id=d1['period_id'])[0]
            ['detail'], {'after': d1})
        for kwargs in (
            {'period_id': 'bad'}, {'period_id': SECRET_TEXT},
            {'driver_label': ''}, {'driver_label': SECRET_TEXT},
            {'action': 'updated'}, {'action': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'offset': -1},
            {'offset': 100001}, {'limit': True}, {'offset': True},
        ):
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                self.store.list_events(TENANT_A, **kwargs)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_and_audit_history(self):
        isolated_path = Path(self.tmp.name) / 'tenant-isolation.sqlite3'
        ids = iter([
            'fat_' + 'a' * 24,  # tenant A first
            'fat_' + 'a' * 24,  # tenant B same id
            'fat_' + 'b' * 24,  # tenant A second
            'fat_' + 'c' * 24,  # tenant B second
        ])
        store = pfr.PilotFatigueRecordRegistry(
            isolated_path, now=lambda: datetime(2026, 10, 1, 8, 0, tzinfo=UTC),
            id_generator=lambda prefix: next(ids))
        self.addCleanup(store.close)
        a_first = store.record_period(
            TENANT_A, 'Operator Shared', period_kind='duty',
            start_at='2026-10-01T08:00:00Z', end_at='2026-10-01T16:00:00Z',
            thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR)
        b_first = store.record_period(
            TENANT_B, 'Operator Shared', period_kind='rest',
            start_at='2026-10-01T00:00:00Z', end_at='2026-10-01T06:00:00Z',
            thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR_B)
        a_second = store.record_period(
            TENANT_A, 'Operator Shared', period_kind='rest',
            start_at='2026-10-01T16:00:00Z', end_at='2026-10-02T00:00:00Z',
            thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR)
        b_second = store.record_period(
            TENANT_B, 'Operator Shared', period_kind='duty',
            start_at='2026-10-01T06:00:00Z', end_at='2026-10-01T20:00:00Z',
            thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR_B)
        self.assertEqual(a_first['period_id'], b_first['period_id'])
        self.assertEqual(a_first['period_id'], 'fat_' + 'a' * 24)
        self.assertEqual(a_first['period_kind'], 'duty')
        self.assertEqual(b_first['period_kind'], 'rest')
        self.assertFalse(a_first['any_breach'])
        self.assertTrue(b_first['rest_below_min'])
        self.assertTrue(b_second['duty_over_max'])
        self.assertEqual(store.get_period(TENANT_A, a_first['period_id']),
                         a_first)
        self.assertEqual(store.get_period(TENANT_B, b_first['period_id']),
                         b_first)
        self.assertEqual(store.get_period(TENANT_A, a_second['period_id']),
                         a_second)
        self.assertIsNone(store.get_period(
            TENANT_A, b_second['period_id']))
        self.assertIsNone(store.get_period(
            TENANT_B, a_second['period_id']))
        missing = 'fat_' + 'f' * 24
        self.assertIsNone(store.get_period(TENANT_A, missing))

        def ids(records):
            return [item['period_id'] for item in records]

        self.assertEqual(ids(store.list_periods(TENANT_A)),
                         ids([a_first, a_second]))
        self.assertEqual(ids(store.list_periods(TENANT_B)),
                         ids([b_first, b_second]))
        self.assertEqual(
            ids(store.list_periods(TENANT_A, breached_only=True)), [])
        self.assertEqual(
            ids(store.list_periods(TENANT_B, breached_only=True)),
            ids([b_first, b_second]))
        self.assertEqual(
            ids(store.list_periods(
                TENANT_A, driver_label='operator shared', period_kind='rest')),
            [a_second['period_id']])
        self.assertEqual(
            ids(store.list_periods(
                TENANT_B, driver_label=' operator   shared ', period_kind='duty')),
            [b_second['period_id']])
        self.assertEqual(store.breach_history(TENANT_A), [])
        self.assertEqual(ids(store.breach_history(TENANT_B)),
                         ids([b_first, b_second]))
        self.assertEqual(store.breach_history(
            TENANT_B, driver_label='Operator Shared'), store.breach_history(TENANT_B))

        events_a = store.list_events(TENANT_A)
        events_b = store.list_events(TENANT_B)
        self.assertEqual(len(events_a), 2)
        self.assertEqual(len(events_b), 2)
        shared_a = store.list_events(
            TENANT_A, period_id=b_first['period_id'])
        shared_b = store.list_events(
            TENANT_B, period_id=b_first['period_id'])
        self.assertEqual(len(shared_a), 1)
        self.assertEqual(len(shared_b), 1)
        self.assertEqual(shared_a[0]['tenant_id'], TENANT_A)
        self.assertEqual(shared_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(shared_a[0]['detail']['after'], a_first)
        self.assertEqual(shared_b[0]['detail']['after'], b_first)
        self.assertEqual(store.list_events(
            TENANT_A, period_id=b_second['period_id']), [])
        self.assertEqual([event['tenant_id'] for event in events_a],
                         [TENANT_A, TENANT_A])
        self.assertEqual([event['tenant_id'] for event in events_b],
                         [TENANT_B, TENANT_B])
        self.assertEqual(
            [event['period_id'] for event in store.list_events(
                TENANT_A, driver_label='operator shared')],
            ids([a_first, a_second]))
        self.assertEqual(
            [event['period_id'] for event in store.list_events(
                TENANT_A, limit=1)], [a_first['period_id']])
        self.assertEqual(store.list_events(TENANT_A, limit=1, offset=9), [])
        self.assertEqual(store.list_events(TENANT_A, action='period_recorded'),
                         events_a)
        with self.assertRaises(pfr.FatigueValidationError):
            store.list_events(TENANT_A, action='changed')
        for bad_id in ('bad', '', ' fat_' + 'a' * 24, 'fat_' + 'G' * 24,
                       123, SECRET_TEXT):
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                store.get_period(TENANT_A, bad_id)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_persistence_reopen_append_only_triggers_and_errors(self):
        duty = self.record(
            driver='Operator Persist', kind='duty',
            start='2026-10-01T08:00:00Z', end='2026-10-01T16:00:00Z',
            actor=ACTOR)
        rest = self.record(
            driver='Operator Persist', kind='rest',
            start='2026-10-01T16:00:00Z', end='2026-10-01T22:00:00Z',
            actor=ACTOR_B, at='2026-10-01T22:00:00Z')
        self.assertFalse(duty['any_breach'])
        self.assertTrue(rest['rest_below_min'])
        self.assertFalse(rest['rest_compliant'])
        self.assertEqual(rest['breach_flags'], ['rest_below_min_hours'])
        history = self.store.list_events(TENANT_A)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]['detail'], {'after': duty})
        self.assertEqual(history[1]['detail'], {'after': rest})
        self.assertEqual(history[1]['actor'], ACTOR_B)
        self.assertEqual(history[1]['at'], '2026-10-01T22:00:00+00:00')
        self.store.close()

        reopened = pfr.PilotFatigueRecordRegistry(
            self.path, now=lambda: datetime(2026, 10, 2, 1, 0, tzinfo=UTC))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_period(TENANT_A, duty['period_id']), duty)
        self.assertEqual(reopened.get_period(TENANT_A, rest['period_id']), rest)
        self.assertEqual(reopened.list_periods(TENANT_A), [duty, rest])
        self.assertEqual(reopened.breach_history(TENANT_A), [rest])
        self.assertEqual(reopened.list_events(TENANT_A), history)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfr.RECORDS_TABLE} SET duration_hours=1 '
                    'WHERE tenant_id=? AND period_id=?',
                    (TENANT_A, duty['period_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfr.RECORDS_TABLE} SET driver_label=? '
                    'WHERE tenant_id=? AND period_id=?',
                    ('tampered', TENANT_A, duty['period_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'DELETE FROM {pfr.RECORDS_TABLE} '
                    'WHERE tenant_id=? AND period_id=?',
                    (TENANT_A, duty['period_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pfr.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pfr.EVENTS_TABLE}')
        self.assertEqual(reopened.list_periods(TENANT_A), [duty, rest])
        self.assertEqual(reopened.list_events(TENANT_A), history)
        for bad_action in ('changed', '', SECRET_TEXT):
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                reopened.list_events(TENANT_A, action=bad_action)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_no_external_determinism_generator_collision_and_errors(self):
        marker = Path(self.tmp.name) / 'synthetic-fatigue-target.txt'
        marker.write_text('SYNTHETIC-A385-NO-EXTERNAL-CALLS', encoding='utf-8')
        ids_one = iter(['fat_' + '9' * 24, 'fat_' + '8' * 24])
        ids_two = iter(['fat_' + '9' * 24, 'fat_' + '8' * 24])

        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch('smtplib.SMTP',
                   side_effect=AssertionError('no smtp')):
            with pfr.PilotFatigueRecordRegistry(
                    ':memory:', now=lambda: date(2026, 10, 1),
                    id_generator=lambda prefix: next(ids_one)) as one, \
                 pfr.PilotFatigueRecordRegistry(
                    ':memory:', now=lambda: date(2026, 10, 1),
                    id_generator=lambda prefix: next(ids_two)) as two:
                a = one.record_period(
                    TENANT_A, 'Operator Det', period_kind='duty',
                    start_at='2026-10-01T00:00:00Z',
                    end_at='2026-10-01T12:00:00Z',
                    thresholds={'max_duty_hours': 12},
                    actor=ACTOR)
                b = two.record_period(
                    TENANT_A, 'Operator Det', period_kind='duty',
                    start_at='2026-10-01T00:00:00Z',
                    end_at='2026-10-01T12:00:00Z',
                    thresholds={'max_duty_hours': 12},
                    actor=ACTOR)
                self.assertEqual(a, b)
                self.assertEqual(a['period_id'], 'fat_' + '9' * 24)
                self.assertEqual(a['recorded_at'],
                                 '2026-10-01T00:00:00+00:00')
                self.assertEqual(a['duration_hours'], 12.0)
                self.assertTrue(a['duty_compliant'])
                self.assertFalse(a['any_breach'])
                ar = one.record_period(
                    TENANT_A, 'Operator Det', period_kind='rest',
                    start_at='2026-10-01T12:00:00Z',
                    end_at='2026-10-01T19:00:00Z',
                    thresholds={'min_rest_hours': 8},
                    actor=ACTOR_B)
                br = two.record_period(
                    TENANT_A, 'Operator Det', period_kind='rest',
                    start_at='2026-10-01T12:00:00Z',
                    end_at='2026-10-01T19:00:00Z',
                    thresholds={'min_rest_hours': 8},
                    actor=ACTOR_B)
                self.assertEqual(ar, br)
                self.assertTrue(ar['rest_below_min'])
                self.assertFalse(ar['rest_compliant'])
                self.assertEqual(one.list_periods(TENANT_A),
                                 two.list_periods(TENANT_A))
                self.assertEqual(one.breach_history(TENANT_A),
                                 two.breach_history(TENANT_A))
                self.assertEqual(one.list_events(TENANT_A),
                                 two.list_events(TENANT_A))
                for record in (a, ar):
                    self.assertTrue(record['caller_supplied_only'])
                    self.assertFalse(
                        record['legal_regulatory_compliance_claimed'])
                    self.assertFalse(record['telematics_data_used'])
                    self.assertEqual(record['external_calls'], 0)
                    blob = json.dumps(record, allow_nan=False)
                    self.assertNotIn(SECRET_MARKER, blob)
                    self.assertNotIn(self.tmp.name, blob)
            with self.assertRaises(pfr.FatigueStorageError):
                one.get_period(TENANT_A, a['period_id'])
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A385-NO-EXTERNAL-CALLS')

        collision = pfr.PilotFatigueRecordRegistry(
            ':memory:', now=lambda: datetime(2026, 10, 1, tzinfo=UTC),
            id_generator=lambda prefix: prefix + 'a' * 24)
        self.addCleanup(collision.close)
        collision.record_period(
            TENANT_A, 'Operator Collision One', period_kind='duty',
            start_at='2026-10-01T00:00:00Z', end_at='2026-10-01T08:00:00Z',
            thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR)
        with self.assertRaises(pfr.FatigueStorageError) as caught:
            collision.record_period(
                TENANT_A, 'Operator Collision Two', period_kind='duty',
                start_at='2026-10-01T00:00:00Z',
                end_at='2026-10-01T08:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Could not allocate fatigue period id')
        self.assertEqual(len(collision.list_periods(TENANT_A)), 1)
        self.assertEqual(len(collision.list_events(TENANT_A)), 1)

        for kwargs in ({'now': 'not-callable'},
                       {'id_generator': 'not-callable'}):
            with self.assertRaises(pfr.FatigueValidationError):
                pfr.PilotFatigueRecordRegistry(':memory:', **kwargs)
        bad_clock = pfr.PilotFatigueRecordRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(pfr.FatigueValidationError) as caught:
            bad_clock.record_period(
                TENANT_A, 'Operator Clock', period_kind='duty',
                end_at='2026-10-01T16:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (lambda prefix: 123,
                          lambda prefix: (_ for _ in ()).throw(
                              RuntimeError(SECRET_TEXT))):
            store = pfr.PilotFatigueRecordRegistry(
                ':memory:', id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(pfr.FatigueValidationError) as caught:
                store.record_period(
                    TENANT_A, 'Operator Generator', period_kind='duty',
                    end_at='2026-10-01T16:00:00Z',
                    thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_path = Path(self.tmp.name) / 'directory-not-a-db'
        bad_path.mkdir()
        with self.assertRaises(pfr.FatigueStorageError) as caught:
            pfr.PilotFatigueRecordRegistry(bad_path).close()
        self.assertEqual(str(caught.exception),
                         'Fatigue record storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = pfr.PilotFatigueRecordRegistry(':memory:')
        closed.close()
        with self.assertRaises(pfr.FatigueStorageError):
            closed.get_period(TENANT_A, 'fat_' + '0' * 24)
        with self.assertRaises(pfr.FatigueStorageError):
            closed.list_periods(TENANT_A)
        with self.assertRaises(pfr.FatigueStorageError):
            closed.list_events(TENANT_A)
        with self.assertRaises(pfr.FatigueStorageError):
            closed.record_period(
                TENANT_A, 'Operator Closed', period_kind='duty',
                start_at='2026-10-01T08:00:00Z',
                end_at='2026-10-01T16:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR)

        probe_store = pfr.PilotFatigueRecordRegistry(
            ':memory:', now=lambda: datetime(2026, 10, 1, 8, 0, tzinfo=UTC),
            id_generator=lambda prefix: prefix + 'b' * 24)
        self.addCleanup(probe_store.close)
        probe = probe_store.record_period(
            TENANT_A, 'Operator Probe', period_kind='duty',
            start_at='2026-10-01T08:00:00Z', end_at='2026-10-01T16:00:00Z',
            thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR)
        records_before = probe_store.list_periods(TENANT_A)
        events_before = probe_store.list_events(TENANT_A)
        bad_calls = [
            lambda: probe_store.record_period(
                '', 'Operator Probe', period_kind='duty',
                end_at='2026-10-01T16:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR),
            lambda: probe_store.record_period(
                TENANT_A, SECRET_TEXT, period_kind='duty',
                end_at='2026-10-01T16:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR),
            lambda: probe_store.record_period(
                TENANT_A, 'Operator Error', period_kind='duty',
                end_at=SECRET_TEXT, thresholds=dict(DEFAULT_THRESHOLDS),
                actor=ACTOR),
            lambda: probe_store.record_period(
                TENANT_A, 'Operator Error', period_kind='duty',
                start_at='2026-10-01T08:00:00Z',
                end_at='2026-10-01T16:00:00Z', thresholds=SECRET_TEXT,
                actor=ACTOR),
            lambda: probe_store.record_period(
                TENANT_A, 'Operator Error', period_kind='duty',
                start_at='2026-10-01T08:00:00Z',
                end_at='2026-10-01T16:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), actor=SECRET_TEXT),
            lambda: probe_store.record_period(
                TENANT_A, 'Operator Error', period_kind='duty',
                start_at='2026-10-01T08:00:00Z',
                end_at='2026-10-01T16:00:00Z',
                thresholds=dict(DEFAULT_THRESHOLDS), actor=ACTOR,
                at=SECRET_TEXT),
            lambda: probe_store.get_period(TENANT_A, SECRET_TEXT),
            lambda: probe_store.list_periods(
                TENANT_A, driver_label=SECRET_TEXT),
            lambda: probe_store.list_periods(
                TENANT_A, period_kind=SECRET_TEXT),
            lambda: probe_store.list_periods(TENANT_A, limit=0),
            lambda: probe_store.list_periods(TENANT_A, offset=-1),
            lambda: probe_store.breach_history(TENANT_A, limit=0),
            lambda: probe_store.breach_history(TENANT_A, offset=-1),
            lambda: probe_store.breach_history(
                TENANT_A, driver_label=SECRET_TEXT),
            lambda: probe_store.list_events(
                TENANT_A, period_id=SECRET_TEXT),
            lambda: probe_store.list_events(
                TENANT_A, driver_label=SECRET_TEXT),
            lambda: probe_store.list_events(TENANT_A, action=SECRET_TEXT),
            lambda: probe_store.list_events(
                TENANT_A, limit=0, offset=-1),
        ]
        for index, action in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(pfr.FatigueValidationError) as caught:
                    action()
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertNotIn(self.tmp.name, str(caught.exception))
        self.assertEqual(probe_store.list_periods(TENANT_A), records_before)
        self.assertEqual(probe_store.list_events(TENANT_A), events_before)
        self.assertEqual(probe_store.get_period(TENANT_A, probe['period_id']),
                         probe)
        self.assertEqual(pfr.PERIOD_KINDS, ('duty', 'rest'))
        self.assertEqual(pfr.EVENT_ACTIONS, ('period_recorded',))
        self.assertEqual(pfr.THRESHOLD_KEYS,
                         ('max_duty_hours', 'min_rest_hours'))
        self.assertEqual(pfr.BREACH_FLAG_NAMES,
                         ('duty_over_max_hours', 'rest_below_min_hours'))


if __name__ == '__main__':
    unittest.main()
