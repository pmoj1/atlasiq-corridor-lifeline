"""A387 deterministic synthetic tests for tenant geofence registry backend.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied labels/coordinates only. No live GPS/telematics,
real location tracking, provider/network/email/deployment calls, customers,
contact details, prices or secrets are used. Proves caller-supplied geofence
definitions (label, opaque site/corridor location, bounded centre lat/lon and
radius), deterministic point-in-geofence evaluation using existing spherical
distance helper, entry/exit event records with injected clock, history/audit
queries, strict tenant isolation, secret-free errors and private persistence/
triggers.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_geofences as gf
from corridor_lifeline import locations

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a387_alpha'
TENANT_B = 'ten_a387_bravo'
TENANT_C = 'ten_a387_charlie'
ACTOR = 'synthetic-admin-a387@example.invalid'
ACTOR_TWO = 'synthetic-operator-a387@example.invalid'
ACTOR_THREE = 'synthetic-auditor-a387@example.invalid'
SECRET_SENTINEL = 'SYNTHETIC-A387-SECRET-7a4c'
GEOFENCE_KEYS = {
    'geofence_id', 'tenant_id', 'label', 'location_label', 'center_lat',
    'center_lon', 'radius_km', 'created_at', 'created_by',
    'caller_supplied_only', 'external_calls',
}
AUDIT_EVENT_KEYS = {
    'event_id', 'tenant_id', 'geofence_id', 'action', 'actor', 'at',
    'detail',
}
TYPED_EVENT_KEYS = {
    'event_id', 'tenant_id', 'geofence_id', 'event_type', 'geofence_label',
    'location_label', 'lat', 'lon', 'inside', 'distance_km', 'occurred_at',
    'recorded_by', 'caller_supplied_only', 'external_calls',
}
EVAL_KEYS = {
    'geofence_id', 'tenant_id', 'label', 'location_label', 'center_lat',
    'center_lon', 'radius_km', 'lat', 'lon', 'distance_km', 'inside',
    'boundary_inclusive', 'caller_supplied_only', 'external_calls',
}
PURE_EVAL_KEYS = {
    'lat', 'lon', 'center_lat', 'center_lon', 'radius_km', 'distance_km',
    'inside', 'boundary_inclusive',
}
GEOFENCE_COLUMNS = {
    'tenant_id', 'geofence_id', 'label', 'label_key', 'location_label',
    'center_lat', 'center_lon', 'radius_km', 'created_at', 'created_by',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'geofence_id', 'action', 'actor', 'at',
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


class GeofenceBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'geofences.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = gf.PilotGeofenceRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, label='site_alpha_fence',
               location_label='site_alpha', center_lat=-20.31,
               center_lon=118.60, radius_km=10.0, actor=ACTOR,
               geofence_id=None, at=None, registry=None):
        return (registry or self.registry).create_geofence(
            tenant, label=label, location_label=location_label,
            center_lat=center_lat, center_lon=center_lon,
            radius_km=radius_km, actor=actor, geofence_id=geofence_id, at=at)


class GeofenceCreationTests(GeofenceBase):
    def test_create_get_list_events_conflicts_and_constants(self):
        first = self.create()
        self.assertEqual(set(first), GEOFENCE_KEYS)
        self.assertEqual(first, {
            'geofence_id': 'geo_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'label': 'site_alpha_fence',
            'location_label': 'site_alpha',
            'center_lat': -20.31,
            'center_lon': 118.60,
            'radius_km': 10.0,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'caller_supplied_only': True,
            'external_calls': 0,
        })
        for field in ('center_lat', 'center_lon', 'radius_km'):
            self.assertIsInstance(first[field], float)
            self.assertNotIsInstance(first[field], bool)
        self.assertIs(first['caller_supplied_only'], True)
        self.assertEqual(first['external_calls'], 0)
        self.assertEqual(self.registry.get_geofence(
            TENANT_A, first['geofence_id']), first)
        self.assertIsNone(self.registry.get_geofence(
            TENANT_A, 'geo_' + 'f' * 24))
        self.assertEqual(self.registry.list_geofences(TENANT_A),
                         {'items': [first], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), AUDIT_EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['geofence_id'], first['geofence_id'])
        self.assertEqual(event['action'], 'geofence_created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'label': 'site_alpha_fence',
            'location_label': 'site_alpha',
            'center_lat': -20.31,
            'center_lon': 118.60,
            'radius_km': 10.0,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, geofence_id=first['geofence_id']), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='geofence_created'), events)
        self.assertEqual(self.registry.list_history(
            TENANT_A, geofence_id=first['geofence_id']), events)
        self.assertEqual(self.registry.list_audit(
            TENANT_A, geofence_id=first['geofence_id']), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='geofence_entry'), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_event_history(TENANT_A),
                         {'items': [], 'count': 0})
        # Second geofence, ordering/filters/duplicates/tenant independence.
        self.advance(seconds=5)
        second = self.create(
            label='corridor_west_fence', location_label='corridor_west',
            center_lat=0.0, center_lon=0.0, radius_km=111.2,
            actor=ACTOR_TWO)
        self.assertEqual(second['geofence_id'], 'geo_' + '0' * 23 + '2')
        self.assertEqual(second['created_at'], iso(self.clock.now))
        self.assertEqual(second['created_by'], ACTOR_TWO)
        listed = self.registry.list_geofences(TENANT_A)
        self.assertEqual(listed['count'], 2)
        self.assertEqual([item['geofence_id'] for item in listed['items']],
                         [second['geofence_id'], first['geofence_id']])
        self.assertEqual(
            [item['geofence_id'] for item in self.registry.list_geofences(
                TENANT_A, label='SITE_ALPHA_FENCE')['items']],
            [first['geofence_id']])
        self.assertEqual(
            [item['geofence_id'] for item in self.registry.list_geofences(
                TENANT_A, location_label='corridor_west')['items']],
            [second['geofence_id']])
        self.assertEqual(
            [item['geofence_id'] for item in self.registry.list_geofences(
                TENANT_A, location_label='site_alpha',
                label='site_alpha_fence')['items']],
            [first['geofence_id']])
        self.assertEqual(self.registry.list_geofences(
            TENANT_A, location_label='missing_location')['count'], 0)
        self.assertEqual(
            [item['geofence_id'] for item in self.registry.list_geofences(
                TENANT_A, limit=1, offset=0)['items']],
            [second['geofence_id']])
        self.assertEqual(
            [item['geofence_id'] for item in self.registry.list_geofences(
                TENANT_A, limit=1, offset=1)['items']],
            [first['geofence_id']])
        self.assertEqual(self.registry.list_geofences(
            TENANT_A, limit=1, offset=5)['count'], 0)
        before_events = self.registry.list_events(TENANT_A)
        for duplicate in ('site_alpha_fence', 'SITE_ALPHA_FENCE'):
            with self.subTest(duplicate=duplicate):
                with self.assertRaises(gf.GeofenceConflictError) as caught:
                    self.create(label=duplicate)
                self.assertEqual(
                    str(caught.exception),
                    'A geofence with this label already exists')
        with self.assertRaises(gf.GeofenceConflictError) as caught:
            self.create(label='duplicate_id_label',
                        geofence_id=first['geofence_id'])
        self.assertEqual(str(caught.exception), 'Geofence already exists')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_geofences(TENANT_A)['count'], 2)
        foreign = self.create(
            TENANT_B, label='site_alpha_fence', location_label='site_bravo',
            center_lat=10.0, center_lon=20.0, radius_km=5.0,
            actor=ACTOR_TWO, geofence_id=first['geofence_id'])
        self.assertEqual(foreign['geofence_id'], first['geofence_id'])
        self.assertEqual(foreign['tenant_id'], TENANT_B)
        self.assertEqual(foreign['location_label'], 'site_bravo')
        self.assertEqual(self.registry.get_geofence(
            TENANT_A, first['geofence_id']), first)
        self.assertEqual(self.registry.list_geofences(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_geofences(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_geofences(TENANT_C)['count'], 0)
        # Constants, aliases, honesty notice and forbidden fields.
        self.assertEqual(gf.GEOFENCE_FORMAT, 'atlasiq-pilot-geofence')
        self.assertEqual(gf.GEOFENCE_VERSION, 1)
        self.assertEqual(gf.GEOFENCE_ID_PREFIX, 'geo_')
        self.assertEqual(gf.EVENT_ACTIONS, (
            'geofence_created', 'geofence_entry', 'geofence_exit'))
        self.assertEqual(gf.EVENT_TYPES, ('entry', 'exit'))
        self.assertIs(gf.BOUNDARY_INCLUSIVE, True)
        self.assertEqual(gf.MAX_RADIUS_KM, 20000.0)
        self.assertEqual(gf.MIN_LATITUDE, -90.0)
        self.assertEqual(gf.MAX_LATITUDE, 90.0)
        self.assertEqual(gf.MIN_LONGITUDE, -180.0)
        self.assertEqual(gf.MAX_LONGITUDE, 180.0)
        self.assertIn('not live GPS', gf.CALLER_SUPPLIED_ONLY_NOTICE)
        self.assertIs(gf.GeofenceRegistry, gf.PilotGeofenceRegistry)
        self.assertIs(gf.PilotGeofenceStore, gf.PilotGeofenceRegistry)
        self.assertIs(gf.PilotGeofenceRegistry.list_history,
                      gf.PilotGeofenceRegistry.list_events)
        self.assertIs(gf.PilotGeofenceRegistry.list_audit,
                      gf.PilotGeofenceRegistry.list_events)
        self.assertEqual(gf.EARTH_RADIUS_KM, locations.EARTH_RADIUS_KM)
        self.assertIn('NOT YET READY FOR PILOTS', gf.__doc__)
        for name in ('PilotGeofenceRegistry', 'GeofenceRegistry',
                     'PilotGeofenceStore', 'GeofenceError',
                     'GeofenceValidationError', 'GeofenceNotFoundError',
                     'GeofenceConflictError', 'GeofenceStorageError',
                     'evaluate_point_in_geofence',
                     'distance_between_points_km'):
            self.assertIn(name, gf.__all__)
        forbidden = {
            'contact', 'email', 'phone', 'customer', 'compliance', 'price',
            'pricing', 'cost', 'gps', 'telematics', 'device_id', 'provider',
            'url', 'tracking', 'live_tracking', 'notes', 'title',
            'description', 'secret', 'password', 'token', 'asset_id',
        }
        for payload in (listed, self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & forbidden, keys & forbidden)


class GeofenceMathTests(unittest.TestCase):
    def test_pure_distance_and_point_in_geofence_bounds(self):
        self.assertEqual(gf.distance_between_points_km(0, 0, 0, 0), 0.0)
        distance = gf.distance_between_points_km(0.0, 0.0, 0.0, 1.0)
        self.assertAlmostEqual(distance, 111.195, places=2)
        self.assertAlmostEqual(
            gf.distance_between_points_km(-20.31, 118.60, -20.31, 118.60),
            0.0)
        self.assertAlmostEqual(
            gf.distance_between_points_km(90, 0, -90, 0),
            gf.EARTH_RADIUS_KM * 3.141592653589793, places=3)
        center = gf.evaluate_point_in_geofence(
            0.0, 0.0, center_lat=0.0, center_lon=0.0, radius_km=0.001)
        self.assertEqual(set(center), PURE_EVAL_KEYS)
        self.assertEqual(center, {
            'lat': 0.0, 'lon': 0.0, 'center_lat': 0.0, 'center_lon': 0.0,
            'radius_km': 0.001, 'distance_km': 0.0, 'inside': True,
            'boundary_inclusive': True,
        })
        inside = gf.evaluate_point_in_geofence(
            0.0, 1.0, center_lat=0.0, center_lon=0.0, radius_km=111.2)
        self.assertIs(inside['inside'], True)
        self.assertAlmostEqual(inside['distance_km'], 111.195, places=2)
        outside = gf.evaluate_point_in_geofence(
            0.0, 1.0, center_lat=0.0, center_lon=0.0, radius_km=111.1)
        self.assertIs(outside['inside'], False)
        # Exact inclusive boundary: radius equal to computed distance is inside;
        # infinitesimally smaller radius is outside.
        exact = gf.evaluate_point_in_geofence(
            0.0, 1.0, center_lat=0.0, center_lon=0.0,
            radius_km=distance)
        self.assertIs(exact['inside'], True)
        self.assertEqual(exact['distance_km'], distance)
        self.assertIs(exact['boundary_inclusive'], True)
        below = gf.evaluate_point_in_geofence(
            0.0, 1.0, center_lat=0.0, center_lon=0.0,
            radius_km=distance - 1e-9)
        self.assertIs(below['inside'], False)
        # Valid coordinate and radius endpoints.
        for lat, lon in ((90.0, 180.0), (-90.0, -180.0), (0.0, 0.0)):
            result = gf.evaluate_point_in_geofence(
                lat, lon, center_lat=lat, center_lon=lon, radius_km=20000.0)
            self.assertIs(result['inside'], True)
            self.assertEqual(result['distance_km'], 0.0)
        for field, bad_values in (
                ('lat', (None, 90.1, -90.1, True, '0', [], float('nan'),
                         float('inf'))),
                ('lon', (None, 180.1, -180.1, True, '0', [], float('nan'),
                         float('inf'))),
                ('center_lat', (None, 90.1, -90.1, True, '0', [],
                                float('nan'), float('inf'))),
                ('center_lon', (None, 180.1, -180.1, True, '0', [],
                                float('nan'), float('inf'))),
                ('radius_km', (None, 0, -1, 20000.1, True, '1', [],
                               float('nan'), float('inf')))):
            for bad in bad_values:
                kwargs = dict(
                    lat=0.0, lon=0.0, center_lat=0.0, center_lon=0.0,
                    radius_km=1.0)
                kwargs[field] = bad
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            gf.GeofenceValidationError) as caught:
                        gf.evaluate_point_in_geofence(**kwargs)
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_pair in ((90.1, 0), (0, 180.1), (True, 0), (0, '0'),
                         (float('nan'), 0), (0, float('inf'))):
            with self.assertRaises(gf.GeofenceValidationError):
                gf.distance_between_points_km(
                    bad_pair[0], bad_pair[1], 0.0, 0.0)


class GeofenceEventTests(GeofenceBase):
    def test_evaluate_entry_exit_history_audit_clock_and_boundary(self):
        fence = self.create(
            label='equator_fence', location_label='station_alpha',
            center_lat=0.0, center_lon=0.0, radius_km=10.0)
        gid = fence['geofence_id']
        evaluation = self.registry.evaluate_geofence_point(
            TENANT_A, gid, lat=0.0, lon=0.05)
        self.assertEqual(set(evaluation), EVAL_KEYS)
        inside_distance = gf.distance_between_points_km(0.0, 0.05, 0.0, 0.0)
        self.assertEqual(evaluation, {
            'geofence_id': gid,
            'tenant_id': TENANT_A,
            'label': 'equator_fence',
            'location_label': 'station_alpha',
            'center_lat': 0.0,
            'center_lon': 0.0,
            'radius_km': 10.0,
            'lat': 0.0,
            'lon': 0.05,
            'distance_km': inside_distance,
            'inside': True,
            'boundary_inclusive': True,
            'caller_supplied_only': True,
            'external_calls': 0,
        })
        outside_eval = self.registry.evaluate_geofence_point(
            TENANT_A, gid, lat=0.0, lon=0.2)
        self.assertIs(outside_eval['inside'], False)
        self.assertGreater(outside_eval['distance_km'], 10.0)
        # Entry event at explicit aware time; clock default for exit event.
        entry = self.registry.record_geofence_event(
            TENANT_A, gid, event_type='entry', lat=0.0, lon=0.05,
            actor=ACTOR_TWO, at=BASE + timedelta(minutes=5))
        self.assertEqual(set(entry), TYPED_EVENT_KEYS)
        self.assertEqual(entry, {
            'event_id': 2,
            'tenant_id': TENANT_A,
            'geofence_id': gid,
            'event_type': 'entry',
            'geofence_label': 'equator_fence',
            'location_label': 'station_alpha',
            'lat': 0.0,
            'lon': 0.05,
            'inside': True,
            'distance_km': inside_distance,
            'occurred_at': iso(BASE + timedelta(minutes=5)),
            'recorded_by': ACTOR_TWO,
            'caller_supplied_only': True,
            'external_calls': 0,
        })
        self.clock.now = BASE + timedelta(minutes=10)
        exit_event = self.registry.record_geofence_event(
            TENANT_A, gid, event_type='exit', lat=0.0, lon=0.2,
            actor=ACTOR_THREE)
        self.assertEqual(exit_event['event_id'], 3)
        self.assertEqual(exit_event['event_type'], 'exit')
        self.assertEqual(exit_event['lat'], 0.0)
        self.assertEqual(exit_event['lon'], 0.2)
        self.assertIs(exit_event['inside'], False)
        self.assertEqual(exit_event['distance_km'],
                         outside_eval['distance_km'])
        self.assertEqual(exit_event['occurred_at'],
                         iso(BASE + timedelta(minutes=10)))
        self.assertEqual(exit_event['recorded_by'], ACTOR_THREE)
        # Inconsistent entry/exit coordinates rejected with no event.
        before_history = self.registry.list_event_history(TENANT_A)
        with self.assertRaises(gf.GeofenceValidationError) as caught:
            self.registry.record_geofence_event(
                TENANT_A, gid, event_type='entry', lat=0.0, lon=0.2,
                actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Entry event requires a point inside the geofence')
        with self.assertRaises(gf.GeofenceValidationError) as caught:
            self.registry.record_geofence_event(
                TENANT_A, gid, event_type='exit', lat=0.0, lon=0.05,
                actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Exit event requires a point outside the geofence')
        self.assertEqual(self.registry.list_event_history(TENANT_A),
                         before_history)
        # Boundary semantics: exact boundary point is inside, so entry works
        # and exit at the boundary is rejected; just outside exit works.
        boundary_distance = gf.distance_between_points_km(0.0, 1.0, 0.0, 0.0)
        boundary_fence = self.create(
            label='boundary_fence', location_label='boundary_station',
            center_lat=0.0, center_lon=0.0, radius_km=boundary_distance)
        boundary_eval = self.registry.evaluate_geofence_point(
            TENANT_A, boundary_fence['geofence_id'], lat=0.0, lon=1.0)
        self.assertIs(boundary_eval['inside'], True)
        boundary_entry = self.registry.record_geofence_event(
            TENANT_A, boundary_fence['geofence_id'], event_type='entry',
            lat=0.0, lon=1.0, actor=ACTOR)
        self.assertEqual(boundary_entry['event_type'], 'entry')
        self.assertIs(boundary_entry['inside'], True)
        with self.assertRaises(gf.GeofenceValidationError) as caught:
            self.registry.record_geofence_event(
                TENANT_A, boundary_fence['geofence_id'], event_type='exit',
                lat=0.0, lon=1.0, actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Exit event requires a point outside the geofence')
        boundary_exit = self.registry.record_geofence_event(
            TENANT_A, boundary_fence['geofence_id'], event_type='exit',
            lat=0.0, lon=1.01, actor=ACTOR)
        self.assertIs(boundary_exit['inside'], False)
        # Typed event history newest-first with type/geofence filters/paging.
        history = self.registry.list_event_history(TENANT_A)
        self.assertEqual(history['count'], 4)
        self.assertEqual([item['event_id'] for item in history['items']],
                         [6, 5, 3, 2])
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_event_history(
                TENANT_A, geofence_id=gid)['items']], [3, 2])
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_event_history(
                TENANT_A, event_type='entry')['items']], [5, 2])
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_event_history(
                TENANT_A, event_type='exit')['items']], [6, 3])
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_event_history(
                TENANT_A, geofence_id=gid, event_type='entry')['items']], [2])
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_event_history(
                TENANT_A, limit=2, offset=0)['items']], [6, 5])
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_event_history(
                TENANT_A, limit=2, offset=2)['items']], [3, 2])
        self.assertEqual(self.registry.list_event_history(
            TENANT_A, limit=1, offset=10)['count'], 0)
        # Audit log chronological all actions with details.
        audit = self.registry.list_events(TENANT_A)
        self.assertEqual(audit['count'], 6)
        self.assertEqual([item['action'] for item in audit['items']], [
            'geofence_created', 'geofence_entry', 'geofence_exit',
            'geofence_created', 'geofence_entry', 'geofence_exit'])
        self.assertEqual([item['event_id'] for item in audit['items']],
                         [1, 2, 3, 4, 5, 6])
        self.assertEqual(audit['items'][1]['detail'], {
            'event_type': 'entry',
            'geofence_label': 'equator_fence',
            'location_label': 'station_alpha',
            'lat': 0.0,
            'lon': 0.05,
            'inside': True,
            'distance_km': inside_distance,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='geofence_entry')['count'], 2)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='geofence_exit')['count'], 2)
        self.assertEqual(self.registry.list_events(
            TENANT_A, geofence_id=gid)['count'], 3)
        self.assertEqual([item['event_id'] for item in self.registry.list_events(
            TENANT_A, limit=2, offset=1)['items']], [2, 3])
        # Missing/foreign ids and invalid query inputs fail fixed/secret-free.
        unknown = 'geo_' + 'f' * 24
        for tenant, target in ((TENANT_A, unknown), (TENANT_B, gid)):
            for call in (
                    lambda t=tenant, g=target: self.registry.evaluate_geofence_point(
                        t, g, lat=0.0, lon=0.0),
                    lambda t=tenant, g=target: self.registry.record_geofence_event(
                        t, g, event_type='entry', lat=0.0, lon=0.0,
                        actor=ACTOR)):
                with self.assertRaises(gf.GeofenceNotFoundError) as caught:
                    call()
                self.assertEqual(str(caught.exception),
                                 'Geofence not found')
        self.assertEqual(self.registry.list_event_history(TENANT_B)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)


class GeofenceQueryValidationTests(GeofenceBase):
    def test_query_validation_and_event_history_errors(self):
        fence = self.create(
            label='query_fence', location_label='site_query',
            center_lat=0.0, center_lon=0.0, radius_km=10.0)
        gid = fence['geofence_id']
        for kwargs in (
                {'label': ''}, {'label': 'bad label'},
                {'label': 'bad/label'}, {'label': 'bad ' + SECRET_SENTINEL},
                {'location_label': ''}, {'location_label': 'bad loc'},
                {'location_label': 'bad ' + SECRET_SENTINEL},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': 1.5}, {'offset': -1}, {'offset': 100001},
                {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(gf.GeofenceValidationError) as caught:
                    self.registry.list_geofences(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'geofence_id': 'bad id'}, {'geofence_id': 'geo_bad'},
                {'geofence_id': 'geo_' + 'g' * 24},
                {'event_type': 'enter'}, {'event_type': 'ENTRY'},
                {'event_type': 1}, {'event_type': SECRET_SENTINEL},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(history=kwargs):
                with self.assertRaises(gf.GeofenceValidationError) as caught:
                    self.registry.list_event_history(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'geofence_id': 'bad id'}, {'geofence_id': 'geo_bad'},
                {'action': 'created'}, {'action': 'entry'}, {'action': 3},
                {'action': True}, {'action': SECRET_SENTINEL},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(audit=kwargs):
                with self.assertRaises(gf.GeofenceValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' geo_x', 'geo_' + 'g' * 24, 'bad id', 3,
                       True, SECRET_SENTINEL):
            with self.assertRaises(gf.GeofenceValidationError) as caught:
                self.registry.get_geofence(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            for call in (
                    lambda i=bad_id: self.registry.evaluate_geofence_point(
                        TENANT_A, i, lat=0.0, lon=0.0),
                    lambda i=bad_id: self.registry.record_geofence_event(
                        TENANT_A, i, event_type='entry', lat=0.0, lon=0.0,
                        actor=ACTOR)):
                with self.assertRaises(gf.GeofenceValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_coord in (
                {'lat': None, 'lon': 0.0}, {'lat': 90.1, 'lon': 0.0},
                {'lat': True, 'lon': 0.0}, {'lat': '0', 'lon': 0.0},
                {'lat': 0.0, 'lon': None}, {'lat': 0.0, 'lon': -180.1},
                {'lat': 0.0, 'lon': True}, {'lat': 0.0, 'lon': []},
                {'lat': float('nan'), 'lon': 0.0},
                {'lat': 0.0, 'lon': float('inf')}):
            for call in (
                    lambda c=bad_coord: self.registry.evaluate_geofence_point(
                        TENANT_A, gid, **c),
                    lambda c=bad_coord: self.registry.record_geofence_event(
                        TENANT_A, gid, event_type='entry', actor=ACTOR, **c)):
                with self.assertRaises(gf.GeofenceValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_event in (None, '', 'enter', 'ENTRY', 'exit ', 3, True,
                          SECRET_SENTINEL):
            with self.assertRaises(gf.GeofenceValidationError) as caught:
                self.registry.record_geofence_event(
                    TENANT_A, gid, event_type=bad_event, lat=0.0, lon=0.0,
                    actor=ACTOR)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (123, [], '', ' actor', 'a b', 'a\x00b',
                          'a' * 255, 'actor ' + SECRET_SENTINEL,
                          'token=' + SECRET_SENTINEL):
            with self.assertRaises(gf.GeofenceValidationError) as caught:
                self.registry.record_geofence_event(
                    TENANT_A, gid, event_type='entry', lat=0.0, lon=0.0,
                    actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in (datetime(2026, 12, 22, 0, 0), 'bad', True, [],
                       SECRET_SENTINEL):
            for call in (
                    lambda a=bad_at: self.registry.create_geofence(
                        TENANT_C, label='at_test', location_label='site_at',
                        center_lat=0.0, center_lon=0.0, radius_km=1.0,
                        actor=ACTOR, at=a),
                    lambda a=bad_at: self.registry.record_geofence_event(
                        TENANT_A, gid, event_type='entry', lat=0.0, lon=0.0,
                        actor=ACTOR, at=a)):
                with self.assertRaises(gf.GeofenceValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_geofences(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_event_history(TENANT_A)['count'],
                         0)


class GeofenceValidationTests(GeofenceBase):
    def test_input_validation_bounds_clock_generator_imports_hygiene(self):
        valid = dict(
            label='site_valid_fence', location_label='site_valid',
            center_lat=0.0, center_lon=0.0, radius_km=1.0, actor=ACTOR)
        for bad_now in (42, 'clock', []):
            with self.assertRaises(gf.GeofenceValidationError):
                gf.PilotGeofenceRegistry(':memory:', now=bad_now)
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(gf.GeofenceValidationError):
                gf.PilotGeofenceRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
        with self.assertRaises(gf.GeofenceValidationError):
            gf.PilotGeofenceRegistry(None)
        bad_dir = self.root / 'as_directory'
        bad_dir.mkdir(mode=0o700)
        with self.assertRaises(gf.GeofenceStorageError):
            gf.PilotGeofenceRegistry(bad_dir)
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten'],
                       ' ' + SECRET_SENTINEL + ' ',
                       'token=' + SECRET_SENTINEL):
            with self.assertRaises(gf.GeofenceValidationError) as caught:
                self.create(tenant, **valid)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for actor in (3, [], '', ' actor', 'actor ', 'a b', 'a\x00b',
                      'a' * 255, 'actor ' + SECRET_SENTINEL,
                      'token=' + SECRET_SENTINEL):
            with self.assertRaises(gf.GeofenceValidationError) as caught:
                self.create(TENANT_C, **{**valid, 'actor': actor})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_labels = (
            None, '', ' label', 'label ', 'bad label', 'bad/label',
            'a' * 129, 7, True, ['label'],
            'label ' + SECRET_SENTINEL, 'token:' + SECRET_SENTINEL)
        for field in ('label', 'location_label'):
            for bad_label in bad_labels:
                with self.subTest(field=field, label=repr(bad_label)):
                    with self.assertRaises(
                            gf.GeofenceValidationError) as caught:
                        self.create(TENANT_C, **{**valid, field: bad_label})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for field, bad_values in (
                ('center_lat', (None, 90.1, -90.1, True, '0', [],
                                float('nan'), float('inf'))),
                ('center_lon', (None, 180.1, -180.1, True, '0', [],
                                float('nan'), float('inf'))),
                ('radius_km', (None, 0, -1, 20000.1, True, '1', [],
                               float('nan'), float('inf')))):
            for bad in bad_values:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            gf.GeofenceValidationError) as caught:
                        self.create(TENANT_C, **{**valid, field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', ' geo_x', 'geo_bad', 'geo_' + 'g' * 24,
                       'gf_' + '0' * 24, 3, True, SECRET_SENTINEL):
            with self.assertRaises(gf.GeofenceValidationError) as caught:
                self.create(TENANT_C, **{**valid, 'geofence_id': bad_id})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_geofences(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        # Boundary labels/coordinates/radius/id/actor/timezone accepted.
        boundary = self.create(
            TENANT_C, label='L' * 128, location_label='loc_' + 'M' * 100,
            center_lat=-90.0, center_lon=180.0, radius_km=20000.0,
            actor=None, geofence_id='geo_' + 'a' * 24,
            at='2026-12-22T08:00:00+08:00')
        self.assertEqual(boundary['geofence_id'], 'geo_' + 'a' * 24)
        self.assertEqual(boundary['created_by'], 'system')
        self.assertEqual(boundary['created_at'], iso(BASE))
        self.assertEqual(boundary['center_lat'], -90.0)
        self.assertEqual(boundary['center_lon'], 180.0)
        self.assertEqual(boundary['radius_km'], 20000.0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 1)
        # Unknown kwargs rejected by signatures (no state mutation).
        fence = self.create(TENANT_A)
        gid = fence['geofence_id']
        before_events = self.registry.list_events(TENANT_A)
        for call in (
                lambda: self.registry.create_geofence(
                    TENANT_A, **valid, live_gps='x'),
                lambda: self.registry.evaluate_geofence_point(
                    TENANT_A, gid, lat=0.0, lon=0.0, device_id='x'),
                lambda: self.registry.record_geofence_event(
                    TENANT_A, gid, event_type='entry', lat=0.0, lon=0.0,
                    actor=ACTOR, tracking=True),
                lambda: self.registry.list_geofences(TENANT_A, gps='x')):
            with self.assertRaises(TypeError):
                call()
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Runtime bad clocks/id generators fail closed secret-free.
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 22, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
        )
        for bad_clock in bad_clocks:
            registry = gf.PilotGeofenceRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(gf.GeofenceError) as caught:
                    registry.create_geofence(TENANT_A, **valid)
                self.assertEqual(str(caught.exception),
                                 'Geofence clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: 'geo_bad',
            lambda prefix: 'gf_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            registry = gf.PilotGeofenceRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(gf.GeofenceError) as caught:
                    registry.create_geofence(TENANT_A, **valid)
                self.assertEqual(str(caught.exception),
                                 'Geofence id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        # Import guard, error hierarchy, doc notice and forbidden keys.
        path = Path(gf.__file__)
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
            'secrets', 'sqlite3', 'threading', 'time', 'locations',
            'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        self.assertIn('locations', imported)
        for forbidden_module in (
                'weather', 'urllib', 'http', 'requests', 'socket',
                'geospatial', 'mapped_route', 'pilot_site_registry',
                'pilot_route_registry', 'pilot_weather_observations'):
            self.assertNotIn(forbidden_module, imported)
        for error_type in (
                gf.GeofenceValidationError, gf.GeofenceNotFoundError,
                gf.GeofenceConflictError, gf.GeofenceStorageError):
            self.assertTrue(issubclass(error_type, gf.GeofenceError))
            self.assertTrue(issubclass(error_type, ValueError))
        self.assertIn('NOT YET READY FOR PILOTS', gf.__doc__)
        forbidden = {
            'contact', 'email', 'phone', 'customer', 'compliance', 'price',
            'pricing', 'cost', 'gps', 'telematics', 'device_id', 'provider',
            'url', 'tracking', 'live_tracking', 'notes', 'title',
            'description', 'secret', 'password', 'token', 'asset_id',
        }
        payloads = (
            fence,
            self.registry.evaluate_geofence_point(
                TENANT_A, gid, lat=0.0, lon=0.0),
            before_events,
        )
        for payload in payloads:
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & forbidden, keys & forbidden)
        self.assertNotIn(SECRET_SENTINEL, json.dumps(payloads, sort_keys=True))


class GeofenceIsolationPersistenceTests(GeofenceBase):
    def test_tenant_isolation_private_persistence_triggers_schema_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nested' / 'geofences.sqlite3'
            clock = MutableClock(BASE)
            fixed_id = 'geo_' + '1' * 24

            def fixed_generator(prefix):
                return fixed_id

            registry = gf.PilotGeofenceRegistry(
                path, now=clock, id_generator=fixed_generator)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                fence_a = registry.create_geofence(
                    TENANT_A, label='shared_label', location_label='site_a',
                    center_lat=0.0, center_lon=0.0, radius_km=10.0,
                    actor=ACTOR)
                fence_b = registry.create_geofence(
                    TENANT_B, label='shared_label', location_label='site_b',
                    center_lat=0.0, center_lon=0.0, radius_km=1.0,
                    actor=ACTOR_TWO)
                self.assertEqual(fence_a['geofence_id'], fixed_id)
                self.assertEqual(fence_b['geofence_id'], fixed_id)
                self.assertEqual(fence_a['tenant_id'], TENANT_A)
                self.assertEqual(fence_b['tenant_id'], TENANT_B)
                self.assertEqual(fence_a['radius_km'], 10.0)
                self.assertEqual(fence_b['radius_km'], 1.0)
                self.assertEqual(registry.get_geofence(
                    TENANT_A, fixed_id), fence_a)
                self.assertEqual(registry.get_geofence(
                    TENANT_B, fixed_id), fence_b)
                point_a = registry.evaluate_geofence_point(
                    TENANT_A, fixed_id, lat=0.0, lon=0.05)
                point_b = registry.evaluate_geofence_point(
                    TENANT_B, fixed_id, lat=0.0, lon=0.05)
                self.assertIs(point_a['inside'], True)
                self.assertIs(point_b['inside'], False)
                entry_a = registry.record_geofence_event(
                    TENANT_A, fixed_id, event_type='entry', lat=0.0,
                    lon=0.05, actor=ACTOR)
                exit_b = registry.record_geofence_event(
                    TENANT_B, fixed_id, event_type='exit', lat=0.0,
                    lon=0.05, actor=ACTOR_TWO,
                    at=BASE + timedelta(minutes=2))
                self.assertEqual(entry_a['tenant_id'], TENANT_A)
                self.assertEqual(entry_a['event_type'], 'entry')
                self.assertEqual(exit_b['tenant_id'], TENANT_B)
                self.assertEqual(exit_b['event_type'], 'exit')
                self.assertEqual(registry.list_events(TENANT_A)['count'], 2)
                self.assertEqual(registry.list_events(TENANT_B)['count'], 2)
                self.assertEqual(registry.list_event_history(
                    TENANT_A)['items'][0]['event_id'], entry_a['event_id'])
                self.assertEqual(registry.list_event_history(
                    TENANT_B)['items'][0]['event_id'], exit_b['event_id'])
                # Foreign tenant C sees nothing and cannot mutate A/B.
                self.assertIsNone(registry.get_geofence(TENANT_C, fixed_id))
                self.assertEqual(registry.list_geofences(
                    TENANT_C)['count'], 0)
                self.assertEqual(registry.list_events(TENANT_C)['count'], 0)
                self.assertEqual(registry.list_event_history(
                    TENANT_C)['count'], 0)
                for call in (
                        lambda: registry.evaluate_geofence_point(
                            TENANT_C, fixed_id, lat=0.0, lon=0.0),
                        lambda: registry.record_geofence_event(
                            TENANT_C, fixed_id, event_type='entry', lat=0.0,
                            lon=0.0, actor=ACTOR)):
                    with self.assertRaises(
                            gf.GeofenceNotFoundError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Geofence not found')
                self.assertEqual(registry.get_geofence(
                    TENANT_A, fixed_id), fence_a)
                self.assertEqual(registry.get_geofence(
                    TENANT_B, fixed_id), fence_b)
                # Exhausted fixed id generator/duplicates write nothing.
                before_a = registry.list_geofences(TENANT_A)
                before_a_events = registry.list_events(TENANT_A)
                with self.assertRaises(gf.GeofenceStorageError) as caught:
                    registry.create_geofence(
                        TENANT_A, label='second_label',
                        location_label='site_a2', center_lat=0.0,
                        center_lon=0.0, radius_km=2.0, actor=ACTOR)
                self.assertEqual(str(caught.exception),
                                 'Could not allocate geofence id')
                self.assertEqual(registry.list_geofences(TENANT_A), before_a)
                self.assertEqual(registry.list_events(TENANT_A),
                                 before_a_events)
                with self.assertRaises(gf.GeofenceConflictError) as caught:
                    registry.create_geofence(
                        TENANT_A, label='SHARED_LABEL',
                        location_label='site_a2', center_lat=0.0,
                        center_lon=0.0, radius_km=2.0, actor=ACTOR)
                self.assertEqual(
                    str(caught.exception),
                    'A geofence with this label already exists')
                with self.assertRaises(gf.GeofenceConflictError) as caught:
                    registry.create_geofence(
                        TENANT_A, label='explicit_duplicate',
                        location_label='site_a2', center_lat=0.0,
                        center_lon=0.0, radius_km=2.0, actor=ACTOR,
                        geofence_id=fixed_id)
                self.assertEqual(str(caught.exception),
                                 'Geofence already exists')
                self.assertEqual(registry.list_geofences(TENANT_A), before_a)
                self.assertEqual(registry.list_events(TENANT_A),
                                 before_a_events)
            finally:
                registry.close()
            # Private persistence/reopen/context/idempotent close.
            with gf.PilotGeofenceRegistry(
                    path, now=lambda: BASE) as reopened:
                self.assertIsInstance(reopened, gf.GeofenceRegistry)
                self.assertIsInstance(reopened, gf.PilotGeofenceStore)
                self.assertEqual(reopened.get_geofence(
                    TENANT_A, fixed_id), fence_a)
                self.assertEqual(reopened.get_geofence(
                    TENANT_B, fixed_id), fence_b)
                self.assertEqual(reopened.list_event_history(
                    TENANT_A)['count'], 1)
                self.assertEqual(reopened.list_event_history(
                    TENANT_B)['count'], 1)
                self.assertEqual(reopened.evaluate_geofence_point(
                    TENANT_A, fixed_id, lat=0.0, lon=0.05)['inside'], True)
                reopened.close()
                reopened.close()
                for call in (
                        lambda: reopened.get_geofence(TENANT_A, fixed_id),
                        lambda: reopened.list_geofences(TENANT_A),
                        lambda: reopened.list_events(TENANT_A),
                        lambda: reopened.list_event_history(TENANT_A),
                        lambda: reopened.evaluate_geofence_point(
                            TENANT_A, fixed_id, lat=0.0, lon=0.0),
                        lambda: reopened.record_geofence_event(
                            TENANT_A, fixed_id, event_type='entry', lat=0.0,
                            lon=0.0, actor=ACTOR),
                        lambda: reopened.create_geofence(
                            TENANT_A, label='after_close',
                            location_label='site_after', center_lat=0.0,
                            center_lon=0.0, radius_km=1.0, actor=ACTOR)):
                    with self.assertRaises(
                            gf.GeofenceStorageError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Geofence storage unavailable')
            # Schema columns, no extra tables, raw bytes and triggers.
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                    " AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    gf.GEOFENCE_TABLE, gf.EVENTS_TABLE,
                })
                columns = {
                    table: {row[1] for row in db.execute(
                        'PRAGMA table_info(' + table + ')')}
                    for table in tables
                }
                self.assertEqual(columns[gf.GEOFENCE_TABLE],
                                 GEOFENCE_COLUMNS)
                self.assertEqual(columns[gf.EVENTS_TABLE], EVENT_COLUMNS)
                forbidden_columns = (
                    'contact', 'email', 'phone', 'customer', 'compliance',
                    'price', 'cost', 'gps', 'telematics', 'device', 'provider',
                    'url', 'tracking', 'notes', 'title', 'description',
                    'password', 'secret', 'token')
                for table_columns in columns.values():
                    for column in table_columns:
                        lowered = column.lower()
                        for marker in forbidden_columns:
                            self.assertNotIn(marker, lowered)
                for statement, params in (
                        ('DELETE FROM ' + gf.GEOFENCE_TABLE
                         + ' WHERE tenant_id=? AND geofence_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + gf.GEOFENCE_TABLE
                         + ' SET radius_km=5.0 WHERE tenant_id=?'
                         ' AND geofence_id=?', (TENANT_A, fixed_id)),
                        ('UPDATE ' + gf.GEOFENCE_TABLE
                         + " SET label='tamper' WHERE tenant_id=?"
                         ' AND geofence_id=?', (TENANT_A, fixed_id)),
                        ('UPDATE ' + gf.GEOFENCE_TABLE
                         + ' SET center_lat=1.0 WHERE tenant_id=?'
                         ' AND geofence_id=?', (TENANT_A, fixed_id)),
                        ('DELETE FROM ' + gf.EVENTS_TABLE
                         + ' WHERE tenant_id=?', (TENANT_A,)),
                        ('UPDATE ' + gf.EVENTS_TABLE
                         + " SET actor='tamper' WHERE tenant_id=?",
                         (TENANT_A,))):
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(statement, params)
                self.assertEqual(db.execute(
                    'SELECT label, location_label, center_lat, center_lon,'
                    ' radius_km FROM ' + gf.GEOFENCE_TABLE +
                    ' WHERE tenant_id=? AND geofence_id=?',
                    (TENANT_A, fixed_id)).fetchone(),
                    ('shared_label', 'site_a', 0.0, 0.0, 10.0))
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM ' + gf.EVENTS_TABLE
                    + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
            raw = path.read_bytes().lower()
            self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
            for marker in (b'password', b'secret', b'contact_email',
                           b'compliance', b'price', b'telematics'):
                self.assertNotIn(marker, raw)
        # In-memory context manager, aliases and closed-store failures.
        with gf.PilotGeofenceRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, gf.PilotGeofenceStore)
            fence = memory.create_geofence(
                TENANT_A, label='memory_fence',
                location_label='site_memory', center_lat=0.0,
                center_lon=0.0, radius_km=5.0, actor=ACTOR)
            event = memory.record_geofence_event(
                TENANT_A, fence['geofence_id'], event_type='entry',
                lat=0.0, lon=0.01, actor=ACTOR)
            self.assertEqual(event['event_type'], 'entry')
            self.assertIs(event['inside'], True)
        for call in (
                lambda: memory.get_geofence(TENANT_A, fence['geofence_id']),
                lambda: memory.list_geofences(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.list_event_history(TENANT_A),
                lambda: memory.evaluate_geofence_point(
                    TENANT_A, fence['geofence_id'], lat=0.0, lon=0.0)):
            with self.assertRaises(gf.GeofenceStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Geofence storage unavailable')


if __name__ == '__main__':
    unittest.main()
