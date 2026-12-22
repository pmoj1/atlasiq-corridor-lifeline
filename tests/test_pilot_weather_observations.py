"""A377 deterministic synthetic tests for tenant weather observation registry.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied labels/values only. No real weather data, live feed,
provider/network/email/deployment calls, customers, prices or secrets are used.
Proves tenant-scoped caller-supplied observations (site/corridor location
label, condition/source labels, bounded wind/rain/temperature values,
caller-supplied threshold snapshots), deterministic threshold-breach flags,
latest-observation and breach-history queries, append-only audit history,
strict tenant isolation, secret-free errors and private persistence/triggers.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_weather_observations as wo

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a377_alpha'
TENANT_B = 'ten_a377_bravo'
TENANT_C = 'ten_a377_charlie'
ACTOR = 'synthetic-admin-a377@example.invalid'
ACTOR_TWO = 'synthetic-operator-a377@example.invalid'
ACTOR_THREE = 'synthetic-auditor-a377@example.invalid'
SECRET_SENTINEL = 'SYNTHETIC-A377-SECRET-5c9a'
THRESHOLDS = {
    'wind_kmh': 50.0,
    'rain_mm': 20.0,
    'temperature_c': 35.0,
}
OBSERVATION_KEYS = {
    'observation_id', 'tenant_id', 'location_label', 'condition_label',
    'source_label', 'observed_at', 'recorded_at', 'recorded_by', 'wind_kmh',
    'rain_mm', 'temperature_c', 'thresholds', 'breach_flags',
    'breach_metrics', 'any_breach', 'breach_count', 'caller_supplied_only',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'observation_id', 'action', 'actor', 'at',
    'detail',
}
THRESHOLD_KEYS = {'wind_kmh', 'rain_mm', 'temperature_c'}
EVENT_DETAIL_KEYS = {
    'location_label', 'condition_label', 'source_label', 'observed_at',
    'wind_kmh', 'rain_mm', 'temperature_c', 'thresholds', 'breach_metrics',
}
OBSERVATION_COLUMNS = {
    'tenant_id', 'observation_id', 'location_label', 'condition_label',
    'source_label', 'observed_at', 'recorded_at', 'recorded_by', 'wind_kmh',
    'rain_mm', 'temperature_c', 'wind_threshold_kmh', 'rain_threshold_mm',
    'temperature_threshold_c',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'observation_id', 'action', 'actor', 'at',
    'detail',
}


class MutableClock:
    def __init__(self, now):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def all_dict_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_dict_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_dict_keys(item)


class WeatherBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'weather.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = wo.PilotWeatherObservationRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def record(self, tenant=TENANT_A, *, location_label='site_alpha',
               condition_label='heavy_rain',
               source_label='synthetic_operator', wind_kmh=12.5,
               rain_mm=25.0, temperature_c=18.5, thresholds=THRESHOLDS,
               observed_at=None, actor=ACTOR, observation_id=None, at=None,
               registry=None):
        return (registry or self.registry).record_observation(
            tenant, location_label=location_label,
            condition_label=condition_label, source_label=source_label,
            wind_kmh=wind_kmh, rain_mm=rain_mm,
            temperature_c=temperature_c, thresholds=thresholds,
            observed_at=observed_at, actor=actor,
            observation_id=observation_id, at=at)


class WeatherCreationTests(WeatherBase):
    def test_record_get_list_events_conflicts_and_constants(self):
        first = self.record()
        self.assertEqual(set(first), OBSERVATION_KEYS)
        self.assertEqual(first, {
            'observation_id': 'wxo_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'location_label': 'site_alpha',
            'condition_label': 'heavy_rain',
            'source_label': 'synthetic_operator',
            'observed_at': iso(BASE),
            'recorded_at': iso(BASE),
            'recorded_by': ACTOR,
            'wind_kmh': 12.5,
            'rain_mm': 25.0,
            'temperature_c': 18.5,
            'thresholds': {
                'wind_kmh': 50.0, 'rain_mm': 20.0,
                'temperature_c': 35.0,
            },
            'breach_flags': {
                'wind_kmh': False, 'rain_mm': True,
                'temperature_c': False,
            },
            'breach_metrics': ['rain_mm'],
            'any_breach': True,
            'breach_count': 1,
            'caller_supplied_only': True,
            'external_calls': 0,
        })
        for field in ('wind_kmh', 'rain_mm', 'temperature_c'):
            self.assertIsInstance(first[field], float)
            self.assertNotIsInstance(first[field], bool)
        self.assertEqual(set(first['thresholds']), THRESHOLD_KEYS)
        self.assertEqual(set(first['breach_flags']), THRESHOLD_KEYS)
        self.assertIs(first['caller_supplied_only'], True)
        self.assertEqual(first['external_calls'], 0)
        self.assertEqual(self.registry.get_observation(
            TENANT_A, first['observation_id']), first)
        self.assertIsNone(self.registry.get_observation(
            TENANT_A, 'wxo_' + 'f' * 24))
        self.assertEqual(self.registry.list_observations(TENANT_A),
                         {'items': [first], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['observation_id'], first['observation_id'])
        self.assertEqual(event['action'], 'observation_recorded')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(set(event['detail']), EVENT_DETAIL_KEYS)
        self.assertEqual(event['detail'], {
            'location_label': 'site_alpha',
            'condition_label': 'heavy_rain',
            'source_label': 'synthetic_operator',
            'observed_at': iso(BASE),
            'wind_kmh': 12.5,
            'rain_mm': 25.0,
            'temperature_c': 18.5,
            'thresholds': {
                'wind_kmh': 50.0, 'rain_mm': 20.0,
                'temperature_c': 35.0,
            },
            'breach_metrics': ['rain_mm'],
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, observation_id=first['observation_id']), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='observation_recorded'), events)
        self.assertEqual(self.registry.list_history(
            TENANT_A, observation_id=first['observation_id']), events)
        self.assertEqual(self.registry.list_audit(
            TENANT_A, observation_id=first['observation_id']), events)
        # Historical observed_at, multiple breaches and partial thresholds.
        self.advance(seconds=5)
        historical = BASE - timedelta(minutes=10)
        second = self.record(
            location_label='site_alpha', condition_label='wind_and_heat',
            source_label='synthetic_log', wind_kmh=55.0, rain_mm=0.0,
            temperature_c=36.5, thresholds=THRESHOLDS,
            observed_at=historical, actor=ACTOR_TWO)
        self.assertEqual(second['observation_id'], 'wxo_' + '0' * 23 + '2')
        self.assertEqual(second['observed_at'], iso(historical))
        self.assertEqual(second['recorded_at'], iso(self.clock.now))
        self.assertEqual(second['recorded_by'], ACTOR_TWO)
        self.assertEqual(second['breach_flags'], {
            'wind_kmh': True, 'rain_mm': False, 'temperature_c': True,
        })
        self.assertEqual(second['breach_metrics'],
                         ['wind_kmh', 'temperature_c'])
        self.assertEqual(second['breach_count'], 2)
        self.assertIs(second['any_breach'], True)
        self.advance(seconds=10)
        third = self.record(
            location_label='corridor_west', condition_label='fog',
            source_label='synthetic_operator', wind_kmh=5, rain_mm=1,
            temperature_c=10, thresholds={'wind_kmh': 50},
            actor=ACTOR_THREE)
        self.assertEqual(third['observation_id'], 'wxo_' + '0' * 23 + '3')
        self.assertEqual(third['observed_at'], iso(self.clock.now))
        self.assertEqual(third['thresholds'], {
            'wind_kmh': 50.0, 'rain_mm': None, 'temperature_c': None,
        })
        self.assertEqual(third['breach_flags'], {
            'wind_kmh': False, 'rain_mm': False, 'temperature_c': False,
        })
        self.assertEqual(third['breach_metrics'], [])
        self.assertIs(third['any_breach'], False)
        self.assertEqual(third['breach_count'], 0)
        self.assertEqual(third['wind_kmh'], 5.0)
        self.assertEqual(third['rain_mm'], 1.0)
        self.assertEqual(third['temperature_c'], 10.0)
        listed = self.registry.list_observations(TENANT_A)
        self.assertEqual(listed['count'], 3)
        self.assertEqual([item['observation_id'] for item in listed['items']],
                         [third['observation_id'], first['observation_id'],
                          second['observation_id']])
        self.assertEqual(self.registry.latest_observation(TENANT_A), third)
        self.assertEqual(self.registry.latest_observation(
            TENANT_A, location_label='site_alpha'), first)
        self.assertIsNone(self.registry.latest_observation(
            TENANT_A, location_label='site_missing'))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        # Duplicate explicit observation id conflicts per tenant; same id is
        # independent in another tenant.
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(wo.WeatherObservationConflictError) as caught:
            self.record(observation_id=first['observation_id'])
        self.assertEqual(str(caught.exception),
                         'Weather observation already exists')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_observations(TENANT_A)['count'], 3)
        foreign = self.record(
            TENANT_B, location_label='site_bravo', condition_label='clear',
            source_label='synthetic_tenant_b', wind_kmh=1, rain_mm=2,
            temperature_c=3, thresholds={},
            observation_id=first['observation_id'], actor=ACTOR_TWO)
        self.assertEqual(foreign['observation_id'], first['observation_id'])
        self.assertEqual(foreign['tenant_id'], TENANT_B)
        self.assertEqual(foreign['breach_metrics'], [])
        self.assertEqual(self.registry.get_observation(
            TENANT_A, first['observation_id']), first)
        self.assertEqual(self.registry.list_observations(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_observations(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.latest_observation(TENANT_B), foreign)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_observations(TENANT_C)['count'], 0)
        self.assertIsNone(self.registry.latest_observation(TENANT_C))
        # Constants, aliases, honesty notice and forbidden field checks.
        self.assertEqual(wo.WEATHER_OBSERVATION_FORMAT,
                         'atlasiq-pilot-weather-observation')
        self.assertEqual(wo.WEATHER_OBSERVATION_VERSION, 1)
        self.assertEqual(wo.OBSERVATION_ID_PREFIX, 'wxo_')
        self.assertEqual(wo.THRESHOLD_METRICS,
                         ('wind_kmh', 'rain_mm', 'temperature_c'))
        self.assertEqual(wo.EVENT_ACTIONS, ('observation_recorded',))
        self.assertEqual(wo.WIND_KMH_MIN, 0.0)
        self.assertEqual(wo.WIND_KMH_MAX, 500.0)
        self.assertEqual(wo.RAIN_MM_MIN, 0.0)
        self.assertEqual(wo.RAIN_MM_MAX, 2000.0)
        self.assertEqual(wo.TEMPERATURE_C_MIN, -100.0)
        self.assertEqual(wo.TEMPERATURE_C_MAX, 70.0)
        self.assertIn('not real weather data or a live feed',
                      wo.CALLER_SUPPLIED_ONLY_NOTICE)
        self.assertIs(wo.WeatherObservationRegistry,
                      wo.PilotWeatherObservationRegistry)
        self.assertIs(wo.PilotWeatherObservationStore,
                      wo.PilotWeatherObservationRegistry)
        self.assertIs(wo.PilotWeatherObservationRegistry.list_history,
                      wo.PilotWeatherObservationRegistry.list_events)
        self.assertIs(wo.PilotWeatherObservationRegistry.list_audit,
                      wo.PilotWeatherObservationRegistry.list_events)
        self.assertIn('NOT YET READY FOR PILOTS', wo.__doc__)
        for name in ('PilotWeatherObservationRegistry',
                     'WeatherObservationRegistry',
                     'PilotWeatherObservationStore',
                     'WeatherObservationError',
                     'WeatherObservationValidationError',
                     'WeatherObservationConflictError',
                     'WeatherObservationStorageError',
                     'THRESHOLD_METRICS', 'EVENT_ACTIONS',
                     'evaluate_threshold_breaches'):
            self.assertIn(name, wo.__all__)
        forbidden = {
            'url', 'provider', 'provider_url', 'live_feed', 'feed_payload',
            'lat', 'lon', 'latitude', 'longitude', 'email', 'phone',
            'contact', 'customer', 'compliance', 'price', 'pricing', 'cost',
            'note', 'notes', 'title', 'description', 'secret', 'password',
            'token', 'station_id',
        }
        for payload in (listed, self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & forbidden, keys & forbidden)


class WeatherThresholdHelperTests(unittest.TestCase):
    def test_pure_threshold_breaches_boundaries_partial_and_validation(self):
        full = wo.evaluate_threshold_breaches(
            50.0, 20.0, 35.0, THRESHOLDS)
        self.assertEqual(full, {
            'thresholds': {
                'wind_kmh': 50.0, 'rain_mm': 20.0,
                'temperature_c': 35.0,
            },
            'breach_flags': {
                'wind_kmh': True, 'rain_mm': True,
                'temperature_c': True,
            },
            'breach_metrics': ['wind_kmh', 'rain_mm', 'temperature_c'],
            'any_breach': True,
            'breach_count': 3,
        })
        just_below = wo.evaluate_threshold_breaches(
            49.999, 19.999, 34.999, THRESHOLDS)
        self.assertEqual(just_below['breach_flags'], {
            'wind_kmh': False, 'rain_mm': False, 'temperature_c': False,
        })
        self.assertEqual(just_below['breach_metrics'], [])
        self.assertIs(just_below['any_breach'], False)
        self.assertEqual(just_below['breach_count'], 0)
        partial = wo.evaluate_threshold_breaches(
            10, 20, 50, {'rain_mm': 20})
        self.assertEqual(partial['thresholds'], {
            'wind_kmh': None, 'rain_mm': 20.0, 'temperature_c': None,
        })
        self.assertEqual(partial['breach_flags'], {
            'wind_kmh': False, 'rain_mm': True, 'temperature_c': False,
        })
        self.assertEqual(partial['breach_metrics'], ['rain_mm'])
        self.assertEqual(partial['breach_count'], 1)
        empty = wo.evaluate_threshold_breaches(
            100, 100, 50, {})
        self.assertEqual(empty['thresholds'], {
            'wind_kmh': None, 'rain_mm': None, 'temperature_c': None,
        })
        self.assertEqual(empty['breach_flags'], {
            'wind_kmh': False, 'rain_mm': False, 'temperature_c': False,
        })
        self.assertEqual(empty['breach_metrics'], [])
        self.assertIs(empty['any_breach'], False)
        # Metric order is deterministic regardless of threshold dict order.
        ordered = wo.evaluate_threshold_breaches(
            0, 2000, 70, {
                'temperature_c': 70, 'rain_mm': 2000, 'wind_kmh': 0})
        self.assertEqual(ordered['breach_metrics'],
                         ['wind_kmh', 'rain_mm', 'temperature_c'])
        # Numeric domain endpoints are valid; out-of-range/invalid rejected.
        self.assertEqual(wo.evaluate_threshold_breaches(
            0, 0, -100, {})['breach_count'], 0)
        self.assertEqual(wo.evaluate_threshold_breaches(
            500, 2000, 70, {})['breach_count'], 0)
        for field, bad_values in (
                ('wind_kmh', (None, -0.1, 500.1, True, '5', [], float('nan'),
                              float('inf'))),
                ('rain_mm', (None, -0.1, 2000.1, True, '5', [],
                             float('nan'), float('inf'))),
                ('temperature_c', (None, -100.1, 70.1, True, '5', [],
                                   float('nan'), float('inf')))):
            for bad in bad_values:
                kwargs = {'wind_kmh': 1, 'rain_mm': 1,
                          'temperature_c': 1, 'thresholds': {}}
                if field == 'thresholds':
                    kwargs['thresholds'] = bad
                else:
                    kwargs[field] = bad
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            wo.WeatherObservationValidationError) as caught:
                        wo.evaluate_threshold_breaches(**kwargs)
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_thresholds in (
                None, [], 'x', True,
                {'unknown': 1},
                {'unknown': SECRET_SENTINEL},
                {'wind_kmh': -1},
                {'rain_mm': -1},
                {'rain_mm': 2000.1},
                {'temperature_c': -100.1},
                {'temperature_c': 70.1},
                {'wind_kmh': True},
                {'wind_kmh': '50'},
                {'wind_kmh': float('nan')},
                {'wind_kmh': float('inf')},
                {'wind_kmh': None}):
            with self.subTest(thresholds=repr(bad_thresholds)):
                with self.assertRaises(
                        wo.WeatherObservationValidationError) as caught:
                    wo.evaluate_threshold_breaches(1, 1, 1, bad_thresholds)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))


class WeatherQueryAndClockTests(WeatherBase):
    def test_latest_breach_history_filters_pagination_events_and_clock(self):
        first = self.record()
        self.advance(seconds=1)
        second = self.record(
            location_label='site_alpha', condition_label='clear',
            source_label='synthetic_log', wind_kmh=50.0, rain_mm=19.99,
            temperature_c=34.99, thresholds=THRESHOLDS,
            observed_at=BASE - timedelta(minutes=10), actor=ACTOR_TWO)
        self.advance(seconds=1)
        third = self.record(
            location_label='site_alpha', condition_label='windy',
            source_label='synthetic_operator', wind_kmh=60.0, rain_mm=0.0,
            temperature_c=10.0, thresholds={'wind_kmh': 50.0},
            actor=ACTOR_THREE)
        self.advance(seconds=1)
        fourth = self.record(
            location_label='corridor_west', condition_label='fog',
            source_label='synthetic_operator', wind_kmh=5.0, rain_mm=1.0,
            temperature_c=10.0, thresholds=THRESHOLDS)
        self.advance(seconds=1)
        fifth = self.record(
            location_label='site_bravo', condition_label='heat',
            source_label='synthetic_log', wind_kmh=1.0, rain_mm=0.0,
            temperature_c=35.0, thresholds=THRESHOLDS)
        # Ordering newest observed_at first: fifth, fourth, third, first, second.
        all_items = self.registry.list_observations(TENANT_A)
        self.assertEqual(all_items['count'], 5)
        self.assertEqual([item['observation_id']
                          for item in all_items['items']],
                         [fifth['observation_id'], fourth['observation_id'],
                          third['observation_id'], first['observation_id'],
                          second['observation_id']])
        self.assertEqual(all_items['items'], [
            self.registry.get_observation(TENANT_A, item['observation_id'])
            for item in (fifth, fourth, third, first, second)])

        def listed_ids(**kwargs):
            return [item['observation_id']
                    for item in self.registry.list_observations(
                        TENANT_A, **kwargs)['items']]

        self.assertEqual(listed_ids(location_label='site_alpha'),
                         [third['observation_id'], first['observation_id'],
                          second['observation_id']])
        self.assertEqual(listed_ids(condition_label='heavy_rain'),
                         [first['observation_id']])
        self.assertEqual(listed_ids(source_label='synthetic_operator'),
                         [fourth['observation_id'], third['observation_id'],
                          first['observation_id']])
        self.assertEqual(listed_ids(breached=True),
                         [fifth['observation_id'], third['observation_id'],
                          first['observation_id'], second['observation_id']])
        self.assertEqual(listed_ids(breached=False),
                         [fourth['observation_id']])
        self.assertEqual(listed_ids(location_label='site_alpha',
                                    breached=True),
                         [third['observation_id'], first['observation_id'],
                          second['observation_id']])
        self.assertEqual(listed_ids(limit=2, offset=0),
                         [fifth['observation_id'], fourth['observation_id']])
        self.assertEqual(listed_ids(limit=2, offset=2),
                         [third['observation_id'], first['observation_id']])
        self.assertEqual(listed_ids(limit=2, offset=4),
                         [second['observation_id']])
        self.assertEqual(listed_ids(limit=2, offset=10), [])
        self.assertEqual(listed_ids(limit=1, offset=1),
                         [fourth['observation_id']])
        # Latest per tenant and per location.
        self.assertEqual(self.registry.latest_observation(TENANT_A), fifth)
        self.assertEqual(self.registry.latest_observation(
            TENANT_A, location_label='site_alpha'), third)
        self.assertEqual(self.registry.latest_observation(
            TENANT_A, location_label='corridor_west'), fourth)
        self.assertEqual(self.registry.latest_observation(
            TENANT_A, location_label='site_bravo'), fifth)
        # Breach history: any breach then per-metric filtering.
        breach_all = self.registry.breach_history(TENANT_A)
        self.assertEqual(breach_all['count'], 4)
        self.assertEqual([item['observation_id']
                          for item in breach_all['items']],
                         [fifth['observation_id'], third['observation_id'],
                          first['observation_id'], second['observation_id']])
        self.assertEqual(
            [item['observation_id'] for item in self.registry.breach_history(
                TENANT_A, metric='wind_kmh')['items']],
            [third['observation_id'], second['observation_id']])
        self.assertEqual(
            [item['observation_id'] for item in self.registry.breach_history(
                TENANT_A, metric='rain_mm')['items']],
            [first['observation_id']])
        self.assertEqual(
            [item['observation_id'] for item in self.registry.breach_history(
                TENANT_A, metric='temperature_c')['items']],
            [fifth['observation_id']])
        self.assertEqual(
            [item['observation_id'] for item in self.registry.breach_history(
                TENANT_A, location_label='site_alpha')['items']],
            [third['observation_id'], first['observation_id'],
             second['observation_id']])
        self.assertEqual(
            self.registry.breach_history(
                TENANT_A, location_label='corridor_west')['count'], 0)
        self.assertEqual(
            [item['observation_id'] for item in self.registry.breach_history(
                TENANT_A, location_label='site_alpha',
                metric='rain_mm')['items']],
            [first['observation_id']])
        self.assertEqual(
            [item['observation_id'] for item in self.registry.breach_history(
                TENANT_A, limit=1, offset=1)['items']],
            [third['observation_id']])
        self.assertEqual(
            [item['observation_id'] for item in self.registry.breach_history(
                TENANT_A, limit=2, offset=2)['items']],
            [first['observation_id'], second['observation_id']])
        self.assertEqual(
            self.registry.breach_history(TENANT_A, limit=2, offset=10)['count'],
            0)
        # Events chronological/filtered/paginated own-tenant.
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 5)
        self.assertEqual([item['event_id'] for item in events['items']],
                         [1, 2, 3, 4, 5])
        self.assertEqual(self.registry.list_events(
            TENANT_A, observation_id=first['observation_id'])['items'],
            [events['items'][0]])
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='observation_recorded')['count'], 5)
        self.assertEqual([item['event_id'] for item in self.registry.list_events(
            TENANT_A, limit=2, offset=1)['items']], [2, 3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, limit=2, offset=10)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        # Injected clock supplies default observed_at/recorded_at; explicit
        # aware observed_at historical allowed; futures rejected; explicit at
        # overrides clock and allows observed_at up to that instant.
        self.clock.now = BASE + timedelta(hours=2)
        clocked = self.record(
            location_label='site_clock', condition_label='clear',
            source_label='synthetic_clock', wind_kmh=1, rain_mm=1,
            temperature_c=20, thresholds={})
        self.assertEqual(clocked['observed_at'], iso(BASE + timedelta(hours=2)))
        self.assertEqual(clocked['recorded_at'], iso(BASE + timedelta(hours=2)))
        explicit_at = BASE + timedelta(hours=3)
        pinned = self.record(
            location_label='site_pinned', condition_label='clear',
            source_label='synthetic_clock', wind_kmh=1, rain_mm=1,
            temperature_c=20, thresholds={},
            observed_at=BASE + timedelta(hours=3), at=explicit_at)
        self.assertEqual(pinned['observed_at'], iso(explicit_at))
        self.assertEqual(pinned['recorded_at'], iso(explicit_at))
        future_at = BASE + timedelta(hours=4)
        with self.assertRaises(wo.WeatherObservationValidationError) as caught:
            self.record(
                location_label='site_future', condition_label='clear',
                source_label='synthetic_clock', wind_kmh=1, rain_mm=1,
                temperature_c=20, thresholds={},
                observed_at=future_at)
        self.assertEqual(str(caught.exception),
                         'observed_at must not be in the future')
        from_iso = self.record(
            location_label='site_iso', condition_label='clear',
            source_label='synthetic_clock', wind_kmh=1, rain_mm=1,
            temperature_c=20, thresholds={},
            observed_at='2026-12-21T10:00:00+08:00')
        self.assertEqual(from_iso['observed_at'], iso(BASE + timedelta(hours=2)))
        from_epoch = self.record(
            location_label='site_epoch', condition_label='clear',
            source_label='synthetic_clock', wind_kmh=1, rain_mm=1,
            temperature_c=20, thresholds={},
            observed_at=(BASE + timedelta(hours=2)).timestamp())
        self.assertEqual(from_epoch['observed_at'],
                         iso(BASE + timedelta(hours=2)))


class WeatherRecordValidationTests(WeatherBase):
    def test_record_validation_bounds_secret_free_errors_and_boundaries(self):
        valid = dict(
            location_label='site_valid', condition_label='clear',
            source_label='synthetic_source', wind_kmh=1, rain_mm=2,
            temperature_c=3, thresholds={'wind_kmh': 10}, actor=ACTOR)
        for bad_now in (42, 'clock', []):
            with self.assertRaises(wo.WeatherObservationValidationError):
                wo.PilotWeatherObservationRegistry(':memory:', now=bad_now)
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(wo.WeatherObservationValidationError):
                wo.PilotWeatherObservationRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
        with self.assertRaises(wo.WeatherObservationValidationError):
            wo.PilotWeatherObservationRegistry(None)
        bad_dir = self.root / 'as_directory'
        bad_dir.mkdir(mode=0o700)
        with self.assertRaises(wo.WeatherObservationStorageError):
            wo.PilotWeatherObservationRegistry(bad_dir)
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten'],
                       ' ' + SECRET_SENTINEL + ' ',
                       'token=' + SECRET_SENTINEL):
            with self.assertRaises(
                    wo.WeatherObservationValidationError) as caught:
                self.record(tenant, **valid)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for actor in (3, [], '', ' actor', 'actor ',
                      'a b', 'a\x00b', 'a' * 255,
                      'actor ' + SECRET_SENTINEL,
                      'token=' + SECRET_SENTINEL):
            with self.assertRaises(
                    wo.WeatherObservationValidationError) as caught:
                self.record(TENANT_C, **{**valid, 'actor': actor})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_labels = (
            None, '', ' label', 'label ', 'bad label', 'bad/label',
            'a' * 129, 7, True, ['label'],
            'label ' + SECRET_SENTINEL, 'token:' + SECRET_SENTINEL)
        for field in ('location_label', 'condition_label', 'source_label'):
            for bad_label in bad_labels:
                with self.subTest(field=field, label=repr(bad_label)):
                    with self.assertRaises(
                            wo.WeatherObservationValidationError) as caught:
                        self.record(TENANT_C, **{**valid, field: bad_label})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for field, bad_values in (
                ('wind_kmh', (None, -0.1, 500.1, True, '5', [],
                              float('nan'), float('inf'))),
                ('rain_mm', (None, -0.1, 2000.1, True, '5', [],
                             float('nan'), float('inf'))),
                ('temperature_c', (None, -100.1, 70.1, True, '5', [],
                                   float('nan'), float('inf')))):
            for bad in bad_values:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            wo.WeatherObservationValidationError) as caught:
                        self.record(TENANT_C, **{**valid, field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_thresholds in (
                None, [], 'x', True, {'unknown': 1},
                {'unknown': SECRET_SENTINEL}, {'wind_kmh': -1},
                {'rain_mm': 2000.1}, {'temperature_c': 70.1},
                {'wind_kmh': True}, {'wind_kmh': '5'},
                {'wind_kmh': None}, {'wind_kmh': float('nan')}):
            with self.subTest(thresholds=repr(bad_thresholds)):
                with self.assertRaises(
                        wo.WeatherObservationValidationError) as caught:
                    self.record(TENANT_C, **{
                        **valid, 'thresholds': bad_thresholds})
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_observed in ('2026-12-21T00:00:00',
                             datetime(2026, 12, 21, 0, 0), 'not-a-time',
                             True, [], SECRET_SENTINEL,
                             BASE + timedelta(seconds=1)):
            with self.assertRaises(
                    wo.WeatherObservationValidationError) as caught:
                self.record(TENANT_C, **{
                    **valid, 'observed_at': bad_observed})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in (datetime(2026, 12, 21, 0, 0), 'bad', True, [],
                       SECRET_SENTINEL):
            with self.assertRaises(
                    wo.WeatherObservationValidationError) as caught:
                self.record(TENANT_C, **{**valid, 'at': bad_at})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', ' wxo_x', 'wxo_bad', 'wxo_' + 'g' * 24,
                       'obs_' + '0' * 24, 3, True, SECRET_SENTINEL):
            with self.assertRaises(
                    wo.WeatherObservationValidationError) as caught:
                self.record(TENANT_C, **{
                    **valid, 'observation_id': bad_id})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(TypeError):
            self.registry.record_observation(
                TENANT_C, **valid, live_feed_url='x')
        self.assertEqual(self.registry.list_observations(
            TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        # Accepted boundary labels/values/thresholds/id/actor/timezone at.
        boundary = self.record(
            TENANT_C, location_label='L' * 128,
            condition_label='boundary_condition',
            source_label='boundary_source', wind_kmh=500, rain_mm=2000,
            temperature_c=-100,
            thresholds={'wind_kmh': 500, 'rain_mm': 2000,
                        'temperature_c': -100},
            actor=None, observation_id='wxo_' + 'a' * 24,
            at='2026-12-21T08:00:00+08:00')
        self.assertEqual(boundary['observation_id'], 'wxo_' + 'a' * 24)
        self.assertEqual(boundary['location_label'], 'L' * 128)
        self.assertEqual(boundary['recorded_by'], 'system')
        self.assertEqual(boundary['recorded_at'], iso(BASE))
        self.assertEqual(boundary['wind_kmh'], 500.0)
        self.assertEqual(boundary['rain_mm'], 2000.0)
        self.assertEqual(boundary['temperature_c'], -100.0)
        self.assertEqual(boundary['breach_metrics'],
                         ['wind_kmh', 'rain_mm', 'temperature_c'])
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 1)


class WeatherQueryValidationTests(WeatherBase):
    def test_query_validation_runtime_clock_generator_imports_hygiene(self):
        valid_args = dict(
            location_label='site_clock', condition_label='clear',
            source_label='synthetic_source', wind_kmh=1, rain_mm=2,
            temperature_c=3, thresholds={'wind_kmh': 10}, actor=ACTOR)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 21, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
        )
        for bad_clock in bad_clocks:
            registry = wo.PilotWeatherObservationRegistry(
                ':memory:', now=bad_clock)
            try:
                with self.assertRaises(wo.WeatherObservationError) as caught:
                    registry.record_observation(TENANT_A, **valid_args)
                self.assertEqual(str(caught.exception),
                                 'Weather observation clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: 'wxo_bad',
            lambda prefix: 'obs_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            registry = wo.PilotWeatherObservationRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(wo.WeatherObservationError) as caught:
                    registry.record_observation(TENANT_A, **valid_args)
                self.assertEqual(
                    str(caught.exception),
                    'Weather observation id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        # Query validation on a clean own-tenant observation.
        observation = self.record(TENANT_A)
        oid = observation['observation_id']
        before_observation = self.registry.get_observation(TENANT_A, oid)
        before_events = self.registry.list_events(TENANT_A)
        for kwargs in (
                {'location_label': ''}, {'location_label': 'bad label'},
                {'location_label': 'bad/location'},
                {'location_label': 'bad ' + SECRET_SENTINEL},
                {'condition_label': ''}, {'condition_label': 'bad cond'},
                {'source_label': ''}, {'source_label': 'bad/src'},
                {'breached': 1}, {'breached': 'true'}, {'breached': 0},
                {'breached': []}, {'limit': 0}, {'limit': 501},
                {'limit': True}, {'limit': 1.5}, {'offset': -1},
                {'offset': 100001}, {'offset': True}):
            with self.subTest(observation_query=kwargs):
                with self.assertRaises(
                        wo.WeatherObservationValidationError) as caught:
                    self.registry.list_observations(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'location_label': ''},
                {'location_label': 'bad ' + SECRET_SENTINEL},
                {'metric': 'bad'}, {'metric': 'WIND_KMH'},
                {'metric': SECRET_SENTINEL}, {'metric': 3},
                {'metric': True}, {'limit': 0}, {'limit': 501},
                {'limit': True}, {'offset': -1}, {'offset': 100001},
                {'offset': True}):
            with self.subTest(breach_query=kwargs):
                with self.assertRaises(
                        wo.WeatherObservationValidationError) as caught:
                    self.registry.breach_history(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'observation_id': 'bad id'},
                {'observation_id': 'wxo_' + 'g' * 24},
                {'observation_id': 'obs_' + '0' * 24},
                {'action': 'recorded'}, {'action': 3}, {'action': True},
                {'action': SECRET_SENTINEL},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(event_query=kwargs):
                with self.assertRaises(
                        wo.WeatherObservationValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' wxo_x', 'wxo_' + 'g' * 24, 'bad id', 3,
                       True, SECRET_SENTINEL):
            with self.assertRaises(
                    wo.WeatherObservationValidationError) as caught:
                self.registry.get_observation(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for tenant in (None, '', ' ten', 'te n', 't' * 201, 7, True,
                       ' ' + SECRET_SENTINEL + ' '):
            for call in (
                    lambda t=tenant: self.registry.get_observation(t, oid),
                    lambda t=tenant: self.registry.list_observations(t),
                    lambda t=tenant: self.registry.latest_observation(t),
                    lambda t=tenant: self.registry.latest_observation(
                        t, location_label='site_alpha'),
                    lambda t=tenant: self.registry.breach_history(t),
                    lambda t=tenant: self.registry.list_events(t)):
                with self.assertRaises(
                        wo.WeatherObservationValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_label in ('', 'bad label', 'bad/label', 3, True,
                          'bad ' + SECRET_SENTINEL):
            with self.assertRaises(
                    wo.WeatherObservationValidationError) as caught:
                self.registry.latest_observation(
                    TENANT_A, location_label=bad_label)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.get_observation(TENANT_A, oid),
                         before_observation)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Import guard, error hierarchy and forbidden commercial/text keys.
        path = Path(wo.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(
                    alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        for forbidden_module in (
                'weather', 'urllib', 'http', 'requests', 'socket',
                'road_watch', 'global_intelligence'):
            self.assertNotIn(forbidden_module, imported)
        for error_type in (
                wo.WeatherObservationValidationError,
                wo.WeatherObservationConflictError,
                wo.WeatherObservationStorageError):
            self.assertTrue(issubclass(error_type, wo.WeatherObservationError))
            self.assertTrue(issubclass(error_type, ValueError))
        forbidden = {
            'url', 'provider', 'provider_url', 'live_feed', 'feed_payload',
            'lat', 'lon', 'latitude', 'longitude', 'email', 'phone',
            'contact', 'customer', 'compliance', 'price', 'pricing', 'cost',
            'note', 'notes', 'title', 'description', 'secret', 'password',
            'token', 'station_id',
        }
        payloads = (
            before_observation,
            before_events,
            self.registry.latest_observation(TENANT_A),
            self.registry.breach_history(TENANT_A),
        )
        for payload in payloads:
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & forbidden, keys & forbidden)
        self.assertNotIn(SECRET_SENTINEL, json.dumps(payloads, sort_keys=True))


class WeatherIsolationPersistenceTests(WeatherBase):
    def test_tenant_isolation_persistence_triggers_schema_and_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nested' / 'weather.sqlite3'
            clock = MutableClock(BASE)
            fixed_id = 'wxo_' + '1' * 24

            def fixed_generator(prefix):
                return fixed_id

            registry = wo.PilotWeatherObservationRegistry(
                path, now=clock, id_generator=fixed_generator)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                obs_a = registry.record_observation(
                    TENANT_A, location_label='site_alpha',
                    condition_label='heavy_rain',
                    source_label='synthetic_operator', wind_kmh=12.5,
                    rain_mm=25.0, temperature_c=18.5, thresholds=THRESHOLDS,
                    actor=ACTOR)
                obs_b = registry.record_observation(
                    TENANT_B, location_label='site_bravo',
                    condition_label='clear', source_label='synthetic_b',
                    wind_kmh=60.0, rain_mm=1.0, temperature_c=10.0,
                    thresholds=THRESHOLDS, actor=ACTOR_TWO)
                self.assertEqual(obs_a['observation_id'], fixed_id)
                self.assertEqual(obs_b['observation_id'], fixed_id)
                self.assertEqual(obs_a['tenant_id'], TENANT_A)
                self.assertEqual(obs_b['tenant_id'], TENANT_B)
                self.assertEqual(obs_a['breach_flags']['rain_mm'], True)
                self.assertEqual(obs_a['breach_flags']['wind_kmh'], False)
                self.assertEqual(obs_b['breach_flags']['wind_kmh'], True)
                self.assertEqual(obs_b['breach_flags']['rain_mm'], False)
                self.assertEqual(registry.get_observation(
                    TENANT_A, fixed_id), obs_a)
                self.assertEqual(registry.get_observation(
                    TENANT_B, fixed_id), obs_b)
                self.assertEqual([item['tenant_id']
                                  for item in registry.list_observations(
                                      TENANT_A)['items']], [TENANT_A])
                self.assertEqual([item['tenant_id']
                                  for item in registry.list_observations(
                                      TENANT_B)['items']], [TENANT_B])
                self.assertEqual(registry.latest_observation(TENANT_A), obs_a)
                self.assertEqual(registry.latest_observation(TENANT_B), obs_b)
                self.assertEqual(
                    [item['tenant_id'] for item in registry.breach_history(
                        TENANT_A)['items']], [TENANT_A])
                self.assertEqual(
                    [item['tenant_id'] for item in registry.breach_history(
                        TENANT_B)['items']], [TENANT_B])
                self.assertEqual(registry.list_events(TENANT_A)['count'], 1)
                self.assertEqual(registry.list_events(TENANT_B)['count'], 1)
                # Foreign tenant C sees nothing and cannot mutate A/B.
                self.assertIsNone(registry.get_observation(TENANT_C, fixed_id))
                self.assertIsNone(registry.latest_observation(TENANT_C))
                self.assertEqual(registry.list_observations(
                    TENANT_C)['count'], 0)
                self.assertEqual(registry.breach_history(
                    TENANT_C)['count'], 0)
                self.assertEqual(registry.list_events(TENANT_C)['count'], 0)
                self.assertEqual(registry.get_observation(
                    TENANT_A, fixed_id), obs_a)
                self.assertEqual(registry.get_observation(
                    TENANT_B, fixed_id), obs_b)
                # Exhausted fixed id generator: no extra rows/events.
                before_a = registry.list_observations(TENANT_A)
                before_a_events = registry.list_events(TENANT_A)
                with self.assertRaises(
                        wo.WeatherObservationStorageError) as caught:
                    registry.record_observation(
                        TENANT_A, location_label='site_second',
                        condition_label='clear',
                        source_label='synthetic_operator', wind_kmh=1,
                        rain_mm=1, temperature_c=1, thresholds={},
                        actor=ACTOR)
                self.assertEqual(str(caught.exception),
                                 'Could not allocate weather observation id')
                self.assertEqual(registry.list_observations(TENANT_A),
                                 before_a)
                self.assertEqual(registry.list_events(TENANT_A),
                                 before_a_events)
                with self.assertRaises(
                        wo.WeatherObservationConflictError) as caught:
                    registry.record_observation(
                        TENANT_A, location_label='site_dup',
                        condition_label='clear',
                        source_label='synthetic_operator', wind_kmh=1,
                        rain_mm=1, temperature_c=1, thresholds={},
                        actor=ACTOR, observation_id=fixed_id)
                self.assertEqual(str(caught.exception),
                                 'Weather observation already exists')
                self.assertEqual(registry.list_observations(TENANT_A),
                                 before_a)
            finally:
                registry.close()
            # Private persistence across reopen/context/idempotent close.
            with wo.PilotWeatherObservationRegistry(
                    path, now=lambda: BASE) as reopened:
                self.assertIsInstance(reopened, wo.WeatherObservationRegistry)
                self.assertIsInstance(reopened, wo.PilotWeatherObservationStore)
                self.assertEqual(reopened.get_observation(
                    TENANT_A, fixed_id), obs_a)
                self.assertEqual(reopened.get_observation(
                    TENANT_B, fixed_id), obs_b)
                self.assertEqual(reopened.latest_observation(
                    TENANT_A)['breach_metrics'], ['rain_mm'])
                self.assertEqual(reopened.breach_history(
                    TENANT_B)['items'][0]['breach_metrics'], ['wind_kmh'])
                self.assertEqual(reopened.list_events(TENANT_A)['count'], 1)
                self.assertEqual(reopened.list_events(TENANT_B)['count'], 1)
                reopened.close()
                reopened.close()
                for call in (
                        lambda: reopened.get_observation(TENANT_A, fixed_id),
                        lambda: reopened.list_observations(TENANT_A),
                        lambda: reopened.latest_observation(TENANT_A),
                        lambda: reopened.breach_history(TENANT_A),
                        lambda: reopened.list_events(TENANT_A),
                        lambda: reopened.record_observation(
                            TENANT_A, location_label='site_after',
                            condition_label='clear',
                            source_label='synthetic_operator', wind_kmh=1,
                            rain_mm=1, temperature_c=1, thresholds={},
                            actor=ACTOR)):
                    with self.assertRaises(
                            wo.WeatherObservationStorageError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Weather observation storage unavailable')
            # Schema columns, no extra tables, raw bytes and triggers.
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                    " AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    wo.OBSERVATIONS_TABLE, wo.EVENTS_TABLE,
                })
                columns = {
                    table: {row[1] for row in db.execute(
                        'PRAGMA table_info(' + table + ')')}
                    for table in tables
                }
                self.assertEqual(columns[wo.OBSERVATIONS_TABLE],
                                 OBSERVATION_COLUMNS)
                self.assertEqual(columns[wo.EVENTS_TABLE], EVENT_COLUMNS)
                forbidden_columns = (
                    'url', 'provider', 'lat', 'lon', 'latitude', 'longitude',
                    'email', 'phone', 'contact', 'customer', 'compliance',
                    'price', 'cost', 'note', 'title', 'description',
                    'password', 'secret', 'token')
                for table_columns in columns.values():
                    for column in table_columns:
                        lowered = column.lower()
                        for marker in forbidden_columns:
                            self.assertNotIn(marker, lowered)
                for statement, params in (
                        ('DELETE FROM ' + wo.OBSERVATIONS_TABLE
                         + ' WHERE tenant_id=? AND observation_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + wo.OBSERVATIONS_TABLE
                         + ' SET wind_kmh=0 WHERE tenant_id=?'
                         ' AND observation_id=?', (TENANT_A, fixed_id)),
                        ('UPDATE ' + wo.OBSERVATIONS_TABLE
                         + " SET location_label='tamper'"
                         ' WHERE tenant_id=? AND observation_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + wo.OBSERVATIONS_TABLE
                         + ' SET rain_threshold_mm=0 WHERE tenant_id=?'
                         ' AND observation_id=?', (TENANT_A, fixed_id)),
                        ('DELETE FROM ' + wo.EVENTS_TABLE
                         + ' WHERE tenant_id=?', (TENANT_A,)),
                        ('UPDATE ' + wo.EVENTS_TABLE
                         + " SET actor='tamper' WHERE tenant_id=?",
                         (TENANT_A,))):
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(statement, params)
                self.assertEqual(db.execute(
                    'SELECT location_label, wind_kmh, rain_mm,'
                    ' temperature_c FROM ' + wo.OBSERVATIONS_TABLE +
                    ' WHERE tenant_id=? AND observation_id=?',
                    (TENANT_A, fixed_id)).fetchone(),
                    ('site_alpha', 12.5, 25.0, 18.5))
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM ' + wo.EVENTS_TABLE
                    + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
            raw = path.read_bytes().lower()
            self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
            for marker in (b'password', b'secret', b'contact_email',
                           b'compliance', b'price', b'live_feed'):
                self.assertNotIn(marker, raw)
        # In-memory context manager, aliases and closed-store failures.
        with wo.PilotWeatherObservationRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, wo.WeatherObservationStore)
            observation = memory.record_observation(
                TENANT_A, location_label='site_memory',
                condition_label='clear', source_label='synthetic_memory',
                wind_kmh=10, rain_mm=2, temperature_c=20,
                thresholds={'rain_mm': 1}, actor=ACTOR)
            self.assertEqual(observation['breach_metrics'], ['rain_mm'])
            self.assertEqual(memory.latest_observation(
                TENANT_A)['observation_id'], observation['observation_id'])
        for call in (
                lambda: memory.get_observation(
                    TENANT_A, observation['observation_id']),
                lambda: memory.list_observations(TENANT_A),
                lambda: memory.latest_observation(TENANT_A),
                lambda: memory.breach_history(TENANT_A),
                lambda: memory.list_events(TENANT_A)):
            with self.assertRaises(wo.WeatherObservationStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Weather observation storage unavailable')


if __name__ == '__main__':
    unittest.main()
