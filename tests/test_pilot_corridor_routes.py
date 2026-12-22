"""A438 read-only corridor/weather/hazard pilot routes (synthetic local fixtures)."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from corridor_lifeline.mining_server import MiningService, route_for_log

PASSWORD = 'correct-horse-A438'
EMAIL_A = 'a438-alpha@example.invalid'
EMAIL_B = 'a438-beta@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A438-SECRET-MARKER-9173'
ROUTES = ('/api/pilot/corridors', '/api/pilot/weather', '/api/pilot/hazards')
ALLOWED_HOST = '127.0.0.1'


class FakeAdapter:
    def __init__(self, status=None, error=None):
        self.status_value = status
        self.error = error
        self.status_calls = 0
        self.refresh_calls = 0

    def status(self):
        self.status_calls += 1
        if self.error is not None:
            raise self.error
        return copy.deepcopy(self.status_value)

    def refresh(self, *args, **kwargs):
        self.refresh_calls += 1
        raise AssertionError('read-only route must never refresh a provider')

    def start(self, *args, **kwargs):
        raise AssertionError('read-only route must never start a scheduler')

    def stop(self):
        pass

    def close(self):
        pass


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def current_hour(now):
    return now.replace(minute=0, second=0, microsecond=0)


def road_snapshot(now, *, status='ok', fetched_at=None, with_feature=True):
    fetched = (fetched_at or now).isoformat()
    feature = {
        'type': 'Feature',
        'id': 'wa-road:1',
        'geometry': {'type': 'Point', 'coordinates': [115.86, -31.95]},
        'properties': {
            'id': 'wa-road:1', 'layer': 'roads',
            'name': 'Synthetic Road Notice', 'road': 'Synthetic Highway',
            'closure_type': 'Flooding', 'incident_type': 'Flood',
            'traffic_impact': 'Closed', 'region': 'Synthetic Region',
            'status': 'current', 'retrieval_health': 'current',
            'source': 'Main Roads Western Australia / ArcGIS',
            'attribution': 'Main Roads Western Australia, CC BY 4.0',
            'license': 'CC BY 4.0',
            'source_url': 'https://example.invalid/roads',
            'retrieved_at': fetched, 'observed_at': None,
            'notice': 'Synthetic fixture notice, not a real closure.',
        },
    }
    return {
        'status': status, 'checking': False, 'enabled': False,
        'fetched_at': fetched,
        'layers': [{
            'id': 'roads', 'name': 'WA road notices', 'configured': True,
            'available': bool(with_feature),
            'status': status, 'count': 1 if with_feature else 0,
            'total_count': 1 if with_feature else 0,
            'source': 'Main Roads WA',
            'source_url': 'https://example.invalid/roads',
            'retrieved_at': fetched,
            'coverage': 'Synthetic fixture road coverage.',
            'notice': 'Synthetic fixture notice; not a verified closure.',
            'error': None,
        }],
        'features': [feature] if with_feature else [],
        'aircraft_quota': {},
    }


def weather_snapshot(now, *, fetched_at=None, status='ok', with_sites=True):
    hour = current_hour(now)
    fetched = (fetched_at or now).isoformat()
    sites = [{
        'name': 'Synthetic Reference Point', 'state': 'WA',
        'lat': -20.31, 'lon': 118.60,
        'hours': [
            {'time': hour.isoformat(), 'rain_mm': 0.0, 'wind_kmh': 12.5,
             'temp_c': 32.0, 'exposure': 'below threshold', 'rh_pct': 45.0,
             'dewpoint_c': 18.0, 'pressure_hpa': 1010.0,
             'wind_direction_deg': 180.0, 'cloud_pct': 10.0},
            {'time': (hour + timedelta(hours=1)).isoformat(), 'rain_mm': 2.0,
             'wind_kmh': 20.0, 'temp_c': 30.0, 'exposure': 'below threshold',
             'rh_pct': None, 'dewpoint_c': None, 'pressure_hpa': None,
             'wind_direction_deg': None, 'cloud_pct': None},
        ],
    }] if with_sites else []
    dataset = {
        'status': status, 'fetched_at': fetched,
        'model': 'ECMWF AIFS Single', 'model_run_at': None,
        'source_url': 'https://example.invalid/weather',
        'coverage': 'Synthetic fixture point forecast coverage.',
        'gaps': [], 'sites': sites,
    }
    if status == 'error':
        dataset.update(sites=[], error='Synthetic fixture error ' + SECRET_MARKER)
    return dataset


def hazard_snapshot(now, *, fetched_at=None, status='ok', features=None, vic=False):
    fetched = (fetched_at or now).isoformat()
    feature_list = list(features or [])
    if feature_list is None:
        feature_list = []
    return {
        'status': status, 'checking': False, 'enabled': False,
        'fetched_at': fetched,
        'error': None,
        'layers': [{
            'id': 'floods', 'name': 'Floods reports / provider areas',
            'configured': True, 'available': bool(feature_list),
            'status': status if status in ('ok', 'partial', 'stale', 'error') else 'ok',
            'count': len(feature_list), 'total_count': len(feature_list),
            'geometry_counts': {'Point': 0, 'Polygon': len(feature_list), 'MultiPolygon': 0},
            'geometry_role_counts': {},
            'source': 'GDACS / State of Victoria / NASA EONET',
            'coverage': 'Synthetic fixture hazard coverage.',
            'notice': 'Synthetic fixture hazard notice; not verified impact.',
            'gaps': [],
        }],
        'sources': [
            {'id': 'gdacs-fl', 'source_url': 'https://example.invalid/gdacs',
             'configured': True, 'status': status,
             'retrieved_at': fetched, 'generated_at': None,
             'count': len(feature_list), 'coverage': 'Synthetic fixture source.',
             'error': None, 'gaps': []},
        ] + ([{'id': 'vic', 'source_url': 'https://example.invalid/vic',
               'configured': True, 'status': 'ok', 'retrieved_at': fetched,
               'generated_at': None, 'count': 1, 'coverage': 'Victoria fixture.',
               'error': None, 'gaps': []}] if vic else []),
        'features': feature_list,
    }


def hazard_feature(source_id='gdacs-fl', feature_id='gdacs-fl:1', layer='floods'):
    return {
        'type': 'Feature', 'id': feature_id,
        'geometry': {'type': 'Polygon',
                     'coordinates': [[[115.0, -32.0], [116.0, -32.0],
                                      [116.0, -31.0], [115.0, -32.0]]]},
        'properties': {'id': feature_id, 'layer': layer,
                       'source_id': source_id,
                       'geometry_role': 'reported_affected_area',
                       'status': 'current'},
    }


class CorridorRouteBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = now_utc()
        self.service = MiningService(
            self.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant_a = self.service.auth.create_tenant('Synthetic A438 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A438 Beta')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD, 'admin')
        self.fake_roads = FakeAdapter(road_snapshot(self.now))
        self.fake_monitor = FakeAdapter({'status': 'ok', 'weather': weather_snapshot(self.now)})
        self.fake_global = FakeAdapter({
            'status': 'ok', 'events': {},
            'australia': weather_snapshot(self.now, status='ok')})
        self.fake_hazard = FakeAdapter(hazard_snapshot(
            self.now, features=[hazard_feature()]))
        self.service._open_operations = self.fake_roads
        self.service._monitor = self.fake_monitor
        self.service._global_intelligence = self.fake_global
        self.service._hazard_intelligence = self.fake_hazard
        self.urlopen_patch = patch(
            'urllib.request.urlopen',
            side_effect=AssertionError('no live provider call in tests'))
        self.urlopen_patch.start()
        self.addCleanup(self.urlopen_patch.stop)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)

        self.addCleanup(stop)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.csrf = self.service.csrf

    def login(self, email):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': PASSWORD},
            headers={'Origin': self.base, 'X-AtlasIQ-Token': self.csrf})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def request(self, method, path, *, body=None, headers=None):
        merged = {'Origin': self.base, 'X-AtlasIQ-Token': self.csrf}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            merged['Content-Type'] = 'application/json'
        merged.update(headers or {})
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=payload, headers=merged)
            response = connection.getresponse()
            raw = response.read()
            status = response.status
            response_headers = dict(response.getheaders())
        finally:
            connection.close()
        content_type = response_headers.get('Content-Type', '')
        parsed = json.loads(raw.decode('utf-8')) if raw and 'json' in content_type else raw
        return status, parsed, response_headers

    def get(self, path, cookie):
        return self.request('GET', path, headers={'Cookie': cookie})

    def assert_common_headers(self, headers):
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertIn("default-src 'self'", headers.get('Content-Security-Policy', ''))
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        self.assertRegex(headers.get('X-Request-ID', ''), r'^[0-9a-f]{32}$')
        self.assertNotIn('Set-Cookie', headers)


class AuthTenantAndReadOnlyTests(CorridorRouteBase):
    def test_unauthenticated_shared_and_wrong_host_denied_and_tenant_query_ignored(self):
        # Add an own-tenant reading that must never appear in public summaries.
        self.service.pilot_store.insert_readings(
            self.tenant_a, [{
                'site_id': 'alpha-only-secret-site', 'measured_at': self.now.isoformat(),
                'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                'burn_lph': 4200, 'reserve_l': 50000,
                'next_delivery_at': None, 'next_delivery_l': None,
                'delivery_confirmed': False,
            }], actor=EMAIL_A, source='manual')
        status, payload, headers = self.request(
            'GET', '/api/pilot/corridors',
            headers={'Cookie': 'atlasiq_session=shared-demo-cookie', 'Origin': ''})
        self.assertEqual(status, 401)
        self.assertEqual(payload['error'], 'Sign in with a pilot account to continue.')
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assert_common_headers(headers)
        for path in ROUTES:
            status, payload, _ = self.request(
                'GET', path, headers={'Cookie': '', 'Origin': ''})
            self.assertEqual(status, 401, path)
            self.assertNotIn('provenance', payload)
            status, payload, _ = self.request(
                'GET', path, headers={'Cookie': 'atlasiq_pilot_session=invalid',
                                      'Origin': ''})
            self.assertEqual(status, 401, path)
            status, payload, _ = self.request(
                'GET', path, headers={'Cookie': self.login(EMAIL_A),
                                      'Host': 'evil.test'})
            self.assertEqual(status, 403, path)
            self.assertEqual(payload['error'], 'Host not allowed')
        self.assertEqual(self.fake_roads.status_calls, 0)
        self.assertEqual(self.fake_hazard.status_calls, 0)
        self.assertEqual(self.fake_roads.refresh_calls, 0)
        # Pilot-only mode still blocks legacy/demo data routes.
        cookie_a = self.login(EMAIL_A)
        for legacy in ('/api/v1/geospatial/network', '/api/v1/geospatial/sources',
                       '/api/v1/geospatial/hazards', '/api/mining/network',
                       '/office/'):
            status, payload, _ = self.get(legacy, cookie_a)
            self.assertEqual(status, 404, legacy)
            self.assertEqual(payload['error'], 'Not found')
        # Both tenants can read public reference summaries; tenant spoofing is ignored
        # and no tenant A reading/site data leaks into tenant B's payload.
        cookie_b = self.login(EMAIL_B)
        status, payload_b, _ = self.get(
            f'/api/pilot/corridors?tenant_id={self.tenant_a}', cookie_b)
        self.assertEqual(status, 200, payload_b)
        self.assertEqual(payload_b['tenant_id'], self.tenant_b)
        blob = json.dumps(payload_b, sort_keys=True)
        self.assertNotIn(self.tenant_a, blob)
        self.assertNotIn('alpha-only-secret-site', blob)
        self.assertNotIn('alpha', blob.lower())
        status, payload_a, _ = self.get('/api/pilot/corridors', cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(payload_a['tenant_id'], self.tenant_a)
        # Read-only GETs do not add audit rows.
        before = len(self.service.pilot_store.list_audit(self.tenant_a))
        for path in ROUTES:
            status, payload, headers = self.get(path, cookie_a)
            self.assertEqual(status, 200, path)
            self.assert_common_headers(headers)
            self.assertNotIn('request_id', payload)
        self.assertEqual(len(self.service.pilot_store.list_audit(self.tenant_a)), before)
        self.assertEqual(self.fake_roads.refresh_calls, 0)
        self.assertEqual(self.fake_monitor.refresh_calls, 0)
        self.assertEqual(self.fake_global.refresh_calls, 0)
        self.assertEqual(self.fake_hazard.refresh_calls, 0)


class SummaryBehaviourTests(CorridorRouteBase):
    def test_corridor_summary_provenance_fresh_stale_unavailable_and_fixed_errors(self):
        cookie = self.login(EMAIL_A)
        status, payload, _ = self.get('/api/pilot/corridors', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(set(payload), {
            'route', 'tenant_id', 'status', 'available', 'stale', 'fetched_at',
            'generated_at', 'provenance', 'unavailable', 'notice',
            'corridors', 'road_notices'})
        self.assertEqual(payload['route'], 'corridors')
        self.assertEqual(payload['tenant_id'], self.tenant_a)
        self.assertEqual(payload['status'], 'ok')
        self.assertIs(payload['available'], True)
        self.assertIs(payload['stale'], False)
        self.assertEqual(payload['fetched_at'], self.now.isoformat(timespec='microseconds'))
        self.assertIs(payload['provenance']['read_only'], True)
        self.assertIs(payload['provenance']['no_bom_commercial_use'], True)
        self.assertIs(payload['provenance']['live_closure_feed_connected'], False)
        self.assertEqual(payload['unavailable'], [])
        self.assertGreaterEqual(payload['corridors']['count'], 2)
        for item in payload['corridors']['items']:
            self.assertIs(item['simulated'], True)
            self.assertEqual(item['operating_status'], 'unverified')
            self.assertIn('AtlasIQ fictional demonstration seed', item['source'])
        roads = payload['road_notices']
        self.assertEqual(roads['status'], 'ok')
        self.assertIs(roads['available'], True)
        self.assertIs(roads['stale'], False)
        self.assertEqual(roads['count'], 1)
        self.assertEqual(roads['items'][0]['closure_type'], 'Flooding')
        self.assertEqual(roads['provenance']['licence'], 'CC BY 4.0')
        self.assertEqual(roads['provenance']['attribution'],
                         'Main Roads Western Australia, CC BY 4.0')
        self.assertNotIn('event_url', roads['items'][0])

        # Stale cached notices remain visible but are labelled stale.
        old = self.now - timedelta(hours=5)
        self.fake_roads.status_value = road_snapshot(
            self.now, status='stale', fetched_at=old)
        status, stale_payload, _ = self.get('/api/pilot/corridors', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(stale_payload['status'], 'stale')
        self.assertIs(stale_payload['stale'], True)
        self.assertEqual(stale_payload['fetched_at'], old.isoformat(timespec='microseconds'))
        self.assertIs(stale_payload['road_notices']['stale'], True)
        self.assertEqual(stale_payload['road_notices']['count'], 1)

        # Missing notices are labelled unavailable, never an all-clear or invented road.
        self.fake_roads.status_value = road_snapshot(
            self.now, status='error', with_feature=False)
        status, unavailable_payload, _ = self.get('/api/pilot/corridors', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(unavailable_payload['status'], 'partial')
        self.assertIs(unavailable_payload['stale'], True)
        self.assertIs(unavailable_payload['road_notices']['available'], False)
        self.assertEqual(unavailable_payload['road_notices']['count'], 0)
        self.assertEqual(unavailable_payload['road_notices']['items'], [])
        self.assertIn('road_notices',
                      {item['component'] for item in unavailable_payload['unavailable']})
        self.assertIn('not an all-clear',
                      unavailable_payload['road_notices']['reason'])

        # Adapter exceptions never leak secret text; fixed message only.
        self.fake_roads.error = RuntimeError(SECRET_MARKER)
        status, error_payload, _ = self.get('/api/pilot/corridors', cookie)
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET_MARKER, json.dumps(error_payload))
        self.assertEqual(error_payload['road_notices']['status'], 'unavailable')
        self.assertIn('no closure invented', error_payload['road_notices']['reason'])
        self.assertEqual(self.fake_roads.refresh_calls, 0)

    def test_weather_summary_fresh_stale_unavailable_and_no_bom_commercial_use(self):
        cookie = self.login(EMAIL_A)
        status, payload, _ = self.get('/api/pilot/weather', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(set(payload), {
            'route', 'tenant_id', 'status', 'available', 'stale', 'fetched_at',
            'generated_at', 'provenance', 'unavailable', 'notice', 'datasets'})
        self.assertEqual(payload['route'], 'weather')
        self.assertEqual(payload['status'], 'ok')
        self.assertIs(payload['available'], True)
        self.assertIs(payload['stale'], False)
        self.assertEqual(payload['fetched_at'], self.now.isoformat(timespec='microseconds'))
        provenance = payload['provenance']
        self.assertIs(provenance['commercial_use_allowed'], False)
        self.assertIs(provenance['bom_commercial_use'], False)
        self.assertIs(provenance['bom_data_used'], False)
        self.assertEqual(provenance['licence_status'],
                         'evaluation_prototype_commercial_api_licence_not_configured')
        self.assertIn('Open-Meteo', provenance['source'])
        self.assertIn('no Bureau of Meteorology', provenance['notice'])
        for key in ('australia', 'reference_points'):
            dataset = payload['datasets'][key]
            self.assertIs(dataset['available'], True)
            self.assertIs(dataset['stale'], False)
            self.assertEqual(dataset['fetched_at'], self.now.isoformat(timespec='microseconds'))
            self.assertEqual(dataset['site_count'], 1)
            site = dataset['sites'][0]
            self.assertIs(site['current_available'], True)
            self.assertEqual(site['hour_count'], 2)
            self.assertEqual(site['current']['time'], current_hour(self.now).isoformat())
            self.assertEqual(site['current']['rain_mm'], 0.0)
            self.assertEqual(site['current']['wind_kmh'], 12.5)
            self.assertEqual(site['current']['temp_c'], 32.0)
            self.assertEqual(site['current']['rh_pct'], 45.0)

        # Stale/old cache remains visible but explicitly stale.
        old = self.now - timedelta(hours=4)
        stale_dataset = weather_snapshot(self.now, fetched_at=old, status='stale')
        self.fake_monitor.status_value = {'status': 'stale', 'weather': stale_dataset}
        self.fake_global.status_value = {
            'status': 'stale', 'events': {}, 'australia': stale_dataset}
        status, stale_payload, _ = self.get('/api/pilot/weather', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(stale_payload['status'], 'stale')
        self.assertIs(stale_payload['stale'], True)
        self.assertEqual(stale_payload['fetched_at'], old.isoformat(timespec='microseconds'))
        for key in ('australia', 'reference_points'):
            self.assertIs(stale_payload['datasets'][key]['stale'], True)
            self.assertEqual(stale_payload['datasets'][key]['site_count'], 1)

        # Missing/error caches are unavailable; recent frame values stay null.
        self.fake_monitor.status_value = {'status': 'error', 'weather': None}
        self.fake_global.status_value = {
            'status': 'not_checked', 'events': {},
            'australia': {'status': 'not_checked', 'sites': []}}
        status, unavailable_payload, _ = self.get('/api/pilot/weather', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(unavailable_payload['status'], 'unavailable')
        self.assertIs(unavailable_payload['available'], False)
        self.assertIs(unavailable_payload['stale'], True)
        self.assertEqual(
            {item['component'] for item in unavailable_payload['unavailable']},
            {'australia', 'reference_points'})
        for dataset in unavailable_payload['datasets'].values():
            self.assertIs(dataset['available'], False)
            self.assertIs(dataset['stale'], True)
            self.assertEqual(dataset['site_count'], 0)
            self.assertEqual(dataset['sites'], [])
        self.assertNotIn(SECRET_MARKER, json.dumps(unavailable_payload))

        # No-current-hour frames are not filled with future values or invented zeros.
        no_frame = weather_snapshot(self.now, with_sites=True)
        future = current_hour(self.now) + timedelta(hours=3)
        no_frame['sites'][0]['hours'] = [{
            'time': future.isoformat(), 'rain_mm': 9.9, 'wind_kmh': 77.0,
            'temp_c': 40.0, 'exposure': 'below threshold'}]
        self.fake_monitor.status_value = {'status': 'ok', 'weather': no_frame}
        self.fake_global.status_value = {
            'status': 'ok', 'events': {}, 'australia': weather_snapshot(self.now)}
        status, partial_payload, _ = self.get('/api/pilot/weather', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(partial_payload['status'], 'partial')
        self.assertIs(partial_payload['datasets']['reference_points']['available'], False)
        site = partial_payload['datasets']['reference_points']['sites'][0]
        self.assertIs(site['current_available'], False)
        self.assertIsNone(site['current'])
        self.assertIn('not invented', site['reason'])
        self.assertEqual(self.fake_monitor.refresh_calls, 0)
        self.assertEqual(self.fake_global.refresh_calls, 0)

    def test_hazard_summary_fresh_unavailable_public_origin_vic_exclusion_and_no_leak(self):
        cookie = self.login(EMAIL_A)
        sensitive = hazard_snapshot(self.now, features=[hazard_feature()])
        sensitive['sources'][0]['error'] = SECRET_MARKER
        self.fake_hazard.status_value = sensitive
        status, payload, _ = self.get('/api/pilot/hazards', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(set(payload), {
            'route', 'tenant_id', 'status', 'available', 'stale', 'fetched_at',
            'generated_at', 'feature_count', 'provenance', 'unavailable',
            'notice', 'layers', 'sources'})
        self.assertEqual(payload['route'], 'hazards')
        self.assertEqual(payload['status'], 'ok')
        self.assertIs(payload['available'], True)
        self.assertIs(payload['stale'], False)
        self.assertEqual(payload['feature_count'], 1)
        self.assertEqual(payload['fetched_at'], self.now.isoformat(timespec='microseconds'))
        self.assertIs(payload['provenance']['commercial_use_allowed'], False)
        self.assertIs(payload['provenance']['bom_commercial_use'], False)
        self.assertIs(payload['provenance']['public_origin_vic_excluded'], False)
        self.assertEqual(payload['layers'][0]['count'], 1)
        self.assertEqual(payload['layers'][0]['geometry_counts']['Polygon'], 1)
        self.assertEqual(payload['layers'][0]['geometry_role_counts'],
                         {'reported_affected_area': 1})
        self.assertIs(payload['sources'][0]['error_present'], True)
        self.assertIn('details withheld', payload['sources'][0]['error'])
        self.assertNotIn(SECRET_MARKER, json.dumps(payload))
        self.assertEqual(payload['unavailable'], [])

        # Empty/error hazard cache is unavailable, not an all-clear.
        self.fake_hazard.status_value = hazard_snapshot(
            self.now, status='not_checked', features=[])
        status, empty_payload, _ = self.get('/api/pilot/hazards', cookie)
        self.assertEqual(status, 200)
        self.assertEqual(empty_payload['status'], 'unavailable')
        self.assertIs(empty_payload['available'], False)
        self.assertIs(empty_payload['stale'], True)
        self.assertEqual(empty_payload['feature_count'], 0)
        self.assertEqual(empty_payload['layers'][0]['count'], 0)
        self.assertIn('hazards',
                      {item['component'] for item in empty_payload['unavailable']})
        hazard_unavailable = next(
            item for item in empty_payload['unavailable']
            if item['component'] == 'hazards')
        self.assertIn('not an all-clear', hazard_unavailable['reason'])

        # Public origin excludes unresolved Victoria warning geometry.
        self.fake_hazard.status_value = hazard_snapshot(
            self.now, features=[hazard_feature(),
                                hazard_feature('vic', 'vic:secret-123', 'fires')],
            vic=True)
        self.fake_hazard.status_value['layers'].append({
            'id': 'fires', 'name': 'Fires reports / provider areas',
            'configured': True, 'available': True, 'status': 'ok',
            'count': 1, 'total_count': 1, 'source': 'VicEmergency',
            'coverage': 'Victoria fixture.', 'notice': 'Fixture.', 'gaps': []})
        self.service.public_origin = 'https://pilot.example.test'
        status, public_payload, _ = self.get(
            '/api/pilot/hazards', cookie)
        self.assertEqual(status, 200)
        self.assertIs(public_payload['provenance']['public_origin_vic_excluded'], True)
        self.assertEqual(public_payload['feature_count'], 1)
        blob = json.dumps(public_payload)
        self.assertNotIn('vic:secret-123', blob)
        vic_sources = [s for s in public_payload['sources'] if s['id'] == 'vic']
        self.assertEqual(len(vic_sources), 1)
        self.assertEqual(vic_sources[0]['status'], 'unavailable')
        self.assertEqual(vic_sources[0]['count'], 0)
        self.assertIn('no unlicensed data served', vic_sources[0]['error'])
        fires_layer = next(layer for layer in public_payload['layers']
                           if layer['id'] == 'fires')
        self.assertIn('permission_notice', fires_layer)
        self.assertEqual(self.fake_hazard.refresh_calls, 0)


class RouteLoggingTests(unittest.TestCase):
    def test_route_for_log_keeps_fixed_new_templates_and_drops_queries(self):
        for path in ROUTES:
            self.assertEqual(route_for_log(path), path)
            self.assertEqual(route_for_log(path + '?token=secret-query'),
                             path)
        self.assertEqual(route_for_log('/api/pilot/corridors/secret-id'),
                         '/api/pilot/{unmatched}')


if __name__ == '__main__':
    unittest.main()
