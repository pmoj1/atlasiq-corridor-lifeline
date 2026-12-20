"""A77: pilot OpenAPI options-contract drift proof.

Synthetic temp SQLite/loopback only. Checks `docs/api/pilot-openapi.json`
against live `GET /api/pilot/sites/{site_id}/runway` synthetic responses:
documented response/options/option/parameter/runway fields and types match
live payloads, no undocumented response fields appear, every documented
option field is exercised, option query parameter bounds/defaults match live
validation and responses, and the documented 422 Error envelope matches the
live 422 response. Stdlib-only local test; no network beyond loopback.
"""
import json
import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_options
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
TOKEN = 'z' * 32
PASSWORD = 'synthetic-options-password-1'
EMAIL = 'synthetic.options@example.invalid'
REQUEST_ID = re.compile(r'^[0-9a-f]{32}$')


def resolve_ref(spec, schema):
    seen = set()
    while isinstance(schema, dict) and '$ref' in schema:
        ref = schema['$ref']
        assert ref.startswith('#/') and ref not in seen, ref
        seen.add(ref)
        node = spec
        for part in ref[2:].split('/'):
            part = part.replace('~1', '/').replace('~0', '~')
            assert isinstance(node, dict) and part in node, ref
            node = node[part]
        schema = node
    return schema


def json_type_matches(value, expected):
    if expected == 'null':
        return value is None
    if expected == 'boolean':
        return isinstance(value, bool)
    if expected == 'integer':
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == 'number':
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == 'string':
        return isinstance(value, str)
    if expected == 'array':
        return isinstance(value, list)
    if expected == 'object':
        return isinstance(value, dict)
    raise AssertionError(expected)


class OptionsOpenApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
        cls.schemas = cls.spec['components']['schemas']
        cls.runway_op = cls.spec['paths']['/api/pilot/sites/{site_id}/runway']['get']

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant('Synthetic Options Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        self.cookie = self.login()
        self.now = datetime.now(timezone.utc)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, body=None, cookie=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        payload = json.loads(raw) if 'json' in (resp.headers.get('Content-Type') or '') else raw
        return resp.status, payload, resp.headers

    def login(self):
        status, payload, headers = self.request(
            '/api/pilot/login', {'email': EMAIL, 'password': PASSWORD}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def add_reading(self, site_id, **overrides):
        measured = (self.now - timedelta(minutes=5)).isoformat()
        body = {
            'site_id': site_id, 'measured_at': measured,
            'tank_capacity_l': 500000, 'fuel_level_l': 185000,
            'burn_lph': 4200, 'reserve_l': 50000,
            'next_delivery_at': (self.now + timedelta(hours=20)).isoformat(),
            'next_delivery_l': 120000, 'delivery_confirmed': True,
        }
        body.update(overrides)
        status, payload, _ = self.request('/api/pilot/readings', body)
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def assert_schema(self, schema, value, path='$'):
        schema = resolve_ref(self.spec, schema)
        expected_type = schema.get('type')
        if expected_type is not None:
            allowed = expected_type if isinstance(expected_type, list) else [expected_type]
            self.assertTrue(any(json_type_matches(value, item) for item in allowed),
                            f'{path}: {value!r} is not {allowed}')
        if isinstance(value, dict):
            if 'properties' in schema:
                properties = schema['properties']
                self.assertLessEqual(set(value), set(properties),
                                     f'{path}: undocumented fields {sorted(set(value) - set(properties))}')
                for key in schema.get('required', []):
                    self.assertIn(key, value, f'{path}: missing required {key}')
                for key, item in value.items():
                    self.assert_schema(properties[key], item, f'{path}.{key}')
            else:
                self.assertEqual(schema.get('type'), 'object', f'{path}: object without schema')
        elif isinstance(value, list):
            if 'items' in schema:
                for index, item in enumerate(value):
                    self.assert_schema(schema['items'], item, f'{path}[{index}]')
        elif isinstance(value, str) and 'pattern' in schema:
            self.assertRegex(value, schema['pattern'], path)

    def assert_error_envelope(self, response, expected_status):
        status, payload, headers = response
        self.assertEqual(status, expected_status)
        self.assertTrue(headers.get('Content-Type', '').startswith('application/json'))
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertRegex(payload['request_id'], REQUEST_ID)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assert_schema(resolve_ref(self.spec, {'$ref': '#/components/schemas/Error'}),
                           payload, 'Error')
        return payload

    def test_live_runway_schemas_match_openapi_and_have_no_undocumented_fields(self):
        response_schema = self.schemas['RunwayResponse']
        option_schema = self.schemas['RunwayOption']
        options_schema = self.schemas['RunwayOptions']
        self.add_reading('site-default')
        self.add_reading('site-unconfirmed', delivery_confirmed=False)
        self.add_reading('site-missing', next_delivery_at=None, next_delivery_l=None,
                         delivery_confirmed=False)
        self.add_reading('site-low', fuel_level_l=40000)
        # Exercise a live options-unknown response (malformed stored row).
        self.service.pilot_store.insert_readings(
            self.tenant,
            [{'site_id': 'site-unknown',
              'measured_at': (self.now - timedelta(minutes=5)).isoformat(),
              'tank_capacity_l': 500000, 'fuel_level_l': 185000,
              'burn_lph': 0, 'reserve_l': 50000}],
            actor=EMAIL, source='manual')

        cases = [
            ('/api/pilot/sites/site-default/runway', {}),
            ('/api/pilot/sites/site-unconfirmed/runway', {}),
            ('/api/pilot/sites/site-missing/runway', {}),
            ('/api/pilot/sites/site-low/runway', {'topup_litres': '20000'}),
            ('/api/pilot/sites/site-default/runway', {'topup_litres': '400000'}),
            ('/api/pilot/sites/site-default/runway',
             {'delivery_advance_hours': '4', 'safety_buffer_hours': '8',
              'target_runway_hours': '60', 'burn_reduction_pct': '25'}),
            ('/api/pilot/sites/site-unknown/runway', {}),
        ]
        observed_option_keys = set()
        saw_unknown = False
        saw_overflow = False
        for path, query in cases:
            with self.subTest(path=path, query=query):
                suffix = ''
                if query:
                    suffix = '?' + '&'.join(f'{key}={value}' for key, value in query.items())
                status, payload, _ = self.request(path + suffix)
                self.assertEqual(status, 200, payload)
                self.assert_schema(response_schema, payload, 'RunwayResponse')
                self.assertEqual(set(payload), set(response_schema['properties']))
                self.assert_schema(options_schema, payload['options'], 'options')
                options = payload['options']
                if options['unknown']:
                    saw_unknown = True
                    self.assertEqual(options['items'], [])
                    self.assertNotIn('baseline', options)
                    self.assertIn('reason', options)
                else:
                    self.assertEqual(set(options), set(options_schema['properties']) - {'reason'})
                    self.assertEqual(set(options['baseline']),
                                     set(options_schema['properties']['baseline']['properties']))
                    self.assert_schema(options_schema['properties']['baseline'],
                                       options['baseline'], 'options.baseline')
                self.assertEqual(set(options['parameters']),
                                 set(self.schemas['RunwayOptionsParameters']['properties']))
                self.assert_schema(self.schemas['RunwayOptionsParameters'],
                                   options['parameters'], 'options.parameters')
                self.assertEqual(set(options['reading']),
                                 set(options_schema['properties']['reading']['properties']))
                self.assert_schema(options_schema['properties']['reading'],
                                   options['reading'], 'options.reading')
                self.assert_schema(self.schemas['Runway'], payload['runway'], 'runway')
                self.assertLessEqual(set(payload['runway']),
                                     set(self.schemas['Runway']['properties']))
                self.assertLessEqual(
                    set(payload['runway']['assumptions']),
                    set(self.schemas['RunwayAssumptions']['properties']))
                self.assert_schema(self.schemas['RunwayAssumptions'],
                                   payload['runway']['assumptions'], 'runway.assumptions')
                for index, entry in enumerate(options['items']):
                    self.assert_schema(option_schema, entry, f'options.items[{index}]')
                    observed_option_keys.update(entry)
                    required = set(option_schema.get('required', []))
                    self.assertLessEqual(required, set(entry))
                    if entry['status'] == 'capacity_exceeded':
                        saw_overflow = True
        self.assertTrue(saw_unknown)
        self.assertTrue(saw_overflow)
        self.assertEqual(observed_option_keys, set(option_schema['properties']),
                         'every documented option field should be exercised and no extras allowed')

    def test_parameter_bounds_defaults_and_422_envelope_match_live_policy(self):
        params = {item['name']: item for item in self.runway_op['parameters']
                  if item.get('in') == 'query'}
        self.assertEqual(set(params), set(pilot_options.PARAMETER_BOUNDS))
        for name, bounds in pilot_options.PARAMETER_BOUNDS.items():
            schema = params[name]['schema']
            with self.subTest(parameter=name):
                self.assertEqual(schema['type'], 'number')
                self.assertEqual(schema['minimum'], bounds['min'])
                self.assertEqual(schema['maximum'], bounds['max'])
                if bounds['default'] is None:
                    self.assertNotIn('default', schema)
                else:
                    self.assertEqual(schema['default'], bounds['default'])
                self.assertFalse(params[name]['required'])
                text = params[name]['description']
                self.assertIn(str(int(bounds['min'])), text)
                self.assertIn(str(int(bounds['max'])), text)

        # Path site_id maxLength matches route guard (128 allowed, 129 rejected).
        site_schema = next(item['schema'] for item in self.runway_op['parameters']
                           if item.get('in') == 'path' and item['name'] == 'site_id')
        self.assertEqual(site_schema['maxLength'], 128)
        for length in (128, 129):
            status, payload, _ = self.request('/api/pilot/sites/' + 's' * length + '/runway')
            self.assertEqual(status, 404)
            self.assertEqual(set(payload), {'error', 'request_id'})

        self.add_reading('site-a')
        status, payload, _ = self.request('/api/pilot/sites/site-a/runway')
        self.assertEqual(status, 200)
        documented_defaults = {
            name: params[name]['schema'].get('default', None)
            for name in params
        }
        self.assertEqual(payload['options']['parameters'], documented_defaults)
        self.assertEqual(len(payload['options']['items']), 5)

        # Every parameter accepts its documented min and max live and echoes it.
        min_query = {'delivery_advance_hours': 0, 'safety_buffer_hours': 0,
                     'target_runway_hours': 1, 'burn_reduction_pct': 1,
                     'topup_litres': 1}
        max_query = {'delivery_advance_hours': 720, 'safety_buffer_hours': 168,
                     'target_runway_hours': 8760, 'burn_reduction_pct': 90,
                     'topup_litres': 10000000}
        for values in (min_query, max_query):
            query = '&'.join(f'{key}={value}' for key, value in values.items())
            status, payload, _ = self.request('/api/pilot/sites/site-a/runway?' + query)
            self.assertEqual(status, 200, payload)
            self.assert_schema(self.schemas['RunwayResponse'], payload, 'RunwayResponse')
            self.assertEqual(payload['options']['parameters'],
                             {key: float(value) for key, value in values.items()})
            item = next(entry for entry in payload['options']['items']
                        if entry['id'] == 'emergency_topup')
            if values is max_query:
                self.assertFalse(item['available'])
                self.assertEqual(item['status'], 'capacity_exceeded')
            else:
                self.assertTrue(item['available'])

        # Invalid/out-of-bound values return the documented 422 Error envelope.
        response_422 = self.runway_op['responses']['422']
        self.assertEqual(response_422['content']['application/json']['schema'],
                         {'$ref': '#/components/schemas/Error'})
        invalid = {
            'delivery_advance_hours': ('-1', '721', 'secret-marker'),
            'safety_buffer_hours': ('-1', '169', '1e2'),
            'target_runway_hours': ('0', '8761', ''),
            'burn_reduction_pct': ('0', '91', '1.5.2'),
            'topup_litres': ('0', '10000001', 'NaN'),
        }
        for name, values in invalid.items():
            bounds = pilot_options.PARAMETER_BOUNDS[name]
            expected = (f"Invalid {name}; use a number from "
                        f"{int(bounds['min'])} to {int(bounds['max'])}")
            for raw in values:
                with self.subTest(parameter=name, value=raw):
                    response = self.request(
                        f'/api/pilot/sites/site-a/runway?{name}={raw}')
                    error = self.assert_error_envelope(response, 422)
                    self.assertEqual(error['error'], expected)
                    if any(ch.isalpha() for ch in raw) or raw == '1.5.2':
                        self.assertNotIn(raw, error['error'])
        # Duplicate parameter values are rejected by the same static envelope.
        error = self.assert_error_envelope(
            self.request('/api/pilot/sites/site-a/runway?burn_reduction_pct=20&burn_reduction_pct=30'),
            422)
        self.assertEqual(error['error'],
                         'Invalid burn_reduction_pct; use a number from 1 to 90')
        # Unauthenticated options requests stay 401 before parameter validation.
        self.assert_error_envelope(
            self.request('/api/pilot/sites/site-a/runway?burn_reduction_pct=0', cookie=''), 401)


if __name__ == '__main__':
    unittest.main()
