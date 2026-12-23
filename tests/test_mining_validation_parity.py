import copy
import importlib.util
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from corridor_lifeline.mining import calculate_continuity, compare_contingencies, demo_scenario
from corridor_lifeline.mining_server import MiningService

# The typed /api/v1 route needs FastAPI from the documented project
# environment (requirements-platform.lock; same guard as test_api_v1).
# Direct validation and the legacy route are always checked; the typed
# route joins them whenever FastAPI is installed, so a full environment
# still proves rejection/acceptance parity everywhere.
PATHS = (('/api/v1/continuity/scenarios',)
         if importlib.util.find_spec('fastapi') else ()) + ('/api/mining/calculate',)


class UnitValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:' + str(self.server.server_port)
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.service.close(); self.tmp.cleanup()
    def post(self, path, body):
        request = Request(self.base + path, data=json.dumps(body).encode(), headers={
            'Content-Type': 'application/json', 'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf})
        try: response = urlopen(request, timeout=5)
        except HTTPError as exc: response = exc
        return response.status, json.load(response)
    def test_exact_conflicting_unit_currency_repro_rejected_everywhere(self):
        scenario = demo_scenario()
        scenario['inputs'].update(reserve_l=10000, unit='gallons', currency='USD')
        with self.assertRaisesRegex(ValueError, 'unit/currency'):
            calculate_continuity(scenario['inputs'])
        for path in PATHS:
            with self.subTest(path=path):
                status, _ = self.post(path, {'inputs': scenario['inputs'], 'options': []})
                self.assertIn(status, (400, 422))
        with self.service.store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM assessments').fetchone()[0], 0)
    def test_even_canonical_metadata_is_not_a_published_input_field(self):
        for metadata in ({'currency': 'AUD'}, {'unit': 'L'}, {'consumption_unit': 'L/hour'}, {'currency_code': 'USD'}):
            inputs = dict(demo_scenario()['inputs'], **metadata)
            with self.assertRaises(ValueError): calculate_continuity(inputs)
            for path in PATHS:
                self.assertIn(self.post(path, {'inputs': inputs, 'options': []})[0], (400, 422))
    def test_nested_delivery_burn_and_option_metadata_rejected(self):
        base = demo_scenario()
        variants = []
        for field, row in [('deliveries', {'hours': 30, 'quantity_l': 120000, 'confirmed': True, 'quantity_unit': 'gallons'}),
                           ('burn_schedule', {'hours': 1, 'consumption_lph': 2000, 'consumption_units': 'gallons/hour'})]:
            candidate = copy.deepcopy(base); candidate['inputs'][field] = [row]; variants.append(candidate)
        option = copy.deepcopy(base); option['options'][0]['currency'] = 'USD'; variants.append(option)
        override = copy.deepcopy(base); override['options'][0]['overrides']['fuel_unit'] = 'gallons'; variants.append(override)
        for candidate in variants:
            with self.subTest(candidate=candidate):
                with self.assertRaises(ValueError): compare_contingencies(candidate['inputs'], candidate['options'])
                for path in PATHS:
                    self.assertIn(self.post(path, {'inputs': candidate['inputs'], 'options': candidate['options']})[0], (400, 422))
    def test_published_canonical_inputs_schedules_and_money_unchanged(self):
        scenario = demo_scenario()
        scenario['inputs']['reserve_l'] = 10000
        direct = calculate_continuity(scenario['inputs'])
        self.assertAlmostEqual(direct['hours_to_reserve'], 34.4)
        self.assertAlmostEqual(direct['hours_to_physical_depletion'], 38.4)
        self.assertEqual(direct['exposure_aud'], 240000)
        self.assertEqual(direct['rule_version'], '1.3')
        for path in PATHS:
            status, value = self.post(path, {'inputs': scenario['inputs'], 'options': scenario['options']})
            self.assertIn(status, (200, 201))
            self.assertEqual(value['comparison']['baseline']['exposure_aud'], direct['exposure_aud'])
        scenario['inputs'].update(horizon_hours=60, capacity_l=120000,
            deliveries=[{'hours': 30, 'quantity_l': 10000, 'confirmed': True}, {'hours': 40, 'quantity_l': 10000, 'confirmed': False}],
            burn_schedule=[{'hours': 20, 'consumption_lph': 2000}])
        expected = calculate_continuity(scenario['inputs'])
        for path in PATHS:
            _, value = self.post(path, {'inputs': scenario['inputs'], 'options': []})
            self.assertEqual(value['comparison']['baseline'], expected)
