import copy
import json
import math
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from corridor_lifeline.api_v1 import create_app, dispatch
from corridor_lifeline.mining import calculate_continuity, demo_scenario
from corridor_lifeline.mining_sensitivity import sensitivity
from corridor_lifeline.mining_server import MiningService


class SensitivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name)
        self.assessment = self.service.store.save(demo_scenario())
        self.app = create_app(self.service)
    def tearDown(self):
        self.service.close()
        self.tmp.cleanup()
    def post(self, body):
        return dispatch(self.app, 'POST', '/api/v1/continuity/sensitivity',
                        {'content-type': 'application/json'}, json.dumps(body).encode())
    def test_saved_assessment_baseline_and_fixed_horizon_no_side_effects(self):
        key = self.assessment['assessment_id']
        original = self.service.store.load(key)
        with self.service.store.connect() as db:
            before = {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                      for table in ('assessments', 'approvals', 'investigations')}
        with patch.object(self.service, 'refresh_sources', side_effect=AssertionError('No source requests')), \
             patch('corridor_lifeline.mining_ai._request', side_effect=AssertionError('No model requests')), \
             patch('corridor_lifeline.mining_monitor.fetch_weather', side_effect=AssertionError('No weather requests')):
            result, status = self.post({'assessment_id': key})
        self.assertEqual(status, 200)
        self.assertEqual(len(result['matrix']), 5)
        self.assertEqual(sum(len(row['cells']) for row in result['matrix']), 15)
        self.assertEqual(result['baseline']['metrics']['exposure_aud'], 240000.0)
        self.assertEqual(result['baseline']['arrival_offset_hours'], 0)
        self.assertEqual(result['baseline']['consumption_multiplier'], 1)
        self.assertEqual(result['mode'], 'synthetic')
        for row in result['matrix']:
            for cell in row['cells']:
                self.assertEqual(cell['inputs']['horizon_hours'], 48)
                self.assertNotIn('options', cell['inputs'])
                self.assertEqual(cell['inputs']['delivery_hours'], 48 + row['arrival_offset_hours'])
        self.assertEqual(self.service.store.load(key), original)
        self.assertEqual(result['provenance']['assessment_as_of'], original['as_of'])
        with self.service.store.connect() as db:
            self.assertEqual(before, {table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in before})
        json.dumps(result, allow_nan=False)
    def test_negative_shift_invalid_cells_have_no_zero_fallback(self):
        result = sensitivity(self.assessment, [-60, 0], [0, 1])
        self.assertEqual(result['invalid_cells'], 2)
        for cell in result['matrix'][0]['cells']:
            self.assertEqual(cell['status'], 'invalid')
            self.assertIsNone(cell['metrics'])
            self.assertIsNone(cell['inputs'])
            self.assertTrue(cell['error'])
        zero_burn = result['matrix'][1]['cells'][0]
        self.assertEqual(zero_burn['metrics']['interruption_hours'], 0)
        self.assertIsNone(zero_burn['metrics']['hours_to_physical_depletion'])
        self.assertEqual(result['baseline']['metrics']['exposure_aud'], 240000.0)
    def test_explicit_confirmed_arrivals_schedule_and_capacity_preserved(self):
        scenario = demo_scenario()
        scenario['inputs'].update(fuel_l=2, consumption_lph=2, capacity_l=4, horizon_hours=6,
            deliveries=[{'hours': 1, 'quantity_l': 10, 'confirmed': True},
                        {'hours': 3, 'quantity_l': 100, 'confirmed': False}],
            burn_schedule=[{'hours': 2, 'consumption_lph': 1}])
        assessment = self.service.store.save(scenario)
        original = copy.deepcopy(assessment)
        result = sensitivity(assessment, [0, 1], [0, 1, 2])
        base = result['matrix'][0]['cells'][1]
        self.assertEqual(base['metrics']['capacity_overflow_l'], 6)
        self.assertEqual(base['metrics']['interruption_hours'], 2)
        changed = result['matrix'][1]['cells'][2]
        self.assertEqual([row['hours'] for row in changed['inputs']['deliveries']], [2, 4])
        self.assertEqual([row['confirmed'] for row in changed['inputs']['deliveries']], [True, False])
        self.assertEqual(changed['inputs']['consumption_lph'], 4)
        self.assertEqual(changed['inputs']['burn_schedule'][0]['consumption_lph'], 2)
        self.assertEqual(changed['inputs']['burn_schedule'][0]['hours'], 2)
        self.assertEqual(changed['inputs']['horizon_hours'], 6)
        self.assertEqual(result['matrix'][0]['cells'][0]['metrics']['exposure_aud'], 0)
        self.assertEqual(assessment, original)
    def test_exact_half_cent_uses_authoritative_engine(self):
        scenario = demo_scenario()
        scenario['inputs'].update(fuel_l=.1, consumption_lph=1, reserve_l=0,
            delivery_hours=.3, delivery_l=0, downtime_cost_audph=.025)
        assessment = self.service.store.save(scenario)
        result = sensitivity(assessment, [0], [1])
        self.assertEqual(result['baseline']['metrics']['exposure_aud'], .01)
        self.assertEqual(result['matrix'][0]['cells'][0]['metrics']['exposure_aud'], .01)
        self.assertEqual(result['baseline']['metrics']['interruption_hours'], .3 - .1)
    def test_overflow_cell_is_invalid_and_baseline_always_present(self):
        result = sensitivity(self.assessment, [6], [1e308])
        self.assertEqual(result['invalid_cells'], 1)
        self.assertIsNone(result['matrix'][0]['cells'][0]['metrics'])
        self.assertEqual(result['baseline']['status'], 'ok')
        self.assertEqual(result['baseline']['arrival_offset_hours'], 0)
    def test_authoritative_calculator_called_and_no_duplicate_financial_model(self):
        with patch('corridor_lifeline.mining_sensitivity.calculate_continuity', wraps=calculate_continuity) as engine:
            result = sensitivity(self.assessment, [0, 1], [1, 2])
        self.assertEqual(engine.call_count, 5)  # One unchanged baseline plus four actual cells.
        self.assertEqual(result['valid_cells'], 4)
    def test_api_validation_bounds_auth_missing_and_rate_limit(self):
        key = self.assessment['assessment_id']
        denied = TestClient(self.app).post('/api/v1/continuity/sensitivity', json={'assessment_id': key})
        self.assertEqual(denied.status_code, 403)
        for change in ({'arrival_offsets_hours': []}, {'arrival_offsets_hours': list(range(10))},
                       {'consumption_multipliers': [1] * 8}, {'consumption_multipliers': [-1]},
                       {'arrival_offsets_hours': [True]}, {'consumption_multipliers': ['1']},
                       {'arrival_offsets_hours': [math.inf]}, {'consumption_multipliers': [math.nan]}):
            self.assertEqual(self.post({'assessment_id': key, **change})[1], 422)
        self.assertEqual(self.post({'assessment_id': 'missing'})[1], 404)
        self.service.limits.clear()
        for _ in range(10):
            self.assertEqual(self.post({'assessment_id': key, 'arrival_offsets_hours': [0], 'consumption_multipliers': [1]})[1], 200)
        self.assertEqual(self.post({'assessment_id': key})[1], 429)
    def test_typed_delivery_and_burn_reject_bool_negative_and_unknown_fields(self):
        scenario = demo_scenario()
        base = {'inputs': scenario['inputs'], 'options': []}
        for field, rows in (
            ('deliveries', [{'hours': 1, 'quantity_l': 2, 'confirmed': 'true'}]),
            ('deliveries', [{'hours': True, 'quantity_l': 2, 'confirmed': True}]),
            ('deliveries', [{'hours': 1, 'quantity_l': -2, 'confirmed': True}]),
            ('burn_schedule', [{'hours': 1, 'consumption_lph': 2, 'unknown': 0}]),
            ('burn_schedule', [{'hours': 1, 'consumption_lph': True}])):
            body = copy.deepcopy(base)
            body['inputs'][field] = rows
            _, status = dispatch(self.app, 'POST', '/api/v1/continuity/scenarios',
                                 {'content-type': 'application/json'}, json.dumps(body).encode())
            self.assertEqual(status, 422)
        body = copy.deepcopy(base)
        body['inputs']['deliveries'] = [{'hours': 40, 'quantity_l': 10000, 'confirmed': True}]
        body['inputs']['burn_schedule'] = [{'hours': 2, 'consumption_lph': 2000}]
        self.assertEqual(dispatch(self.app, 'POST', '/api/v1/continuity/scenarios',
                                 {'content-type': 'application/json'}, json.dumps(body).encode())[1], 201)

    def test_positive_rate_underflow_is_invalid_not_silent_zero_burn(self):
        scenario = demo_scenario()
        scenario['inputs']['consumption_lph'] = 1e-200
        assessment = self.service.store.save(scenario)
        result = sensitivity(assessment, [0], [1e-200])
        cell = result['matrix'][0]['cells'][0]
        self.assertEqual(cell['status'], 'invalid')
        self.assertIsNone(cell['metrics'])

    def test_maximum_grid_is_bounded_and_finite(self):
        result = sensitivity(self.assessment, list(range(9)), [0, .5, .8, 1, 1.2, 1.5, 2])
        self.assertEqual(result['valid_cells'], 63)
        self.assertEqual(result['invalid_cells'], 0)
        self.assertEqual(len(result['matrix']), 9)
        json.dumps(result, allow_nan=False)
