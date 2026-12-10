import copy
import unittest

from corridor_lifeline.mining import compare_contingencies, demo_scenario


class PlannedContingencyTests(unittest.TestCase):
    def setUp(self):
        self.inputs = dict(demo_scenario()['inputs'], horizon_hours=48,
                           deliveries=[{'hours': 48, 'quantity_l': 120000, 'confirmed': False}],
                           burn_schedule=[{'hours': 12, 'consumption_lph': 5000}])

    def option(self, overrides):
        return {'id': 'test', 'cost_aud': 0, 'overrides': overrides}

    def test_scalar_interventions_replace_schedules_without_mutating_input(self):
        before = copy.deepcopy(self.inputs)
        result = compare_contingencies(self.inputs, [self.option(
            {'delivery_hours': 10, 'delivery_l': 120000, 'consumption_lph': 2000})])
        selected = result['options'][0]
        self.assertEqual(selected['continuity']['interruption_hours'], 0)
        self.assertEqual(selected['continuity']['horizon_hours'], 48)
        self.assertEqual(len(selected['override_effects']), 2)
        self.assertEqual(selected['continuity']['ignored_unconfirmed_deliveries'], 0)
        self.assertEqual(self.inputs, before)

    def test_unchanged_schedule_is_inherited(self):
        result = compare_contingencies(self.inputs, [self.option({})])
        self.assertEqual(result['baseline'], result['options'][0]['continuity'])
        self.assertEqual(result['options'][0]['override_effects'], [])

    def test_explicit_option_schedules_override_scalar_controls(self):
        result = compare_contingencies(self.inputs, [self.option({
            'delivery_hours': 0, 'consumption_lph': 0,
            'deliveries': [], 'burn_schedule': [{'hours': 0, 'consumption_lph': 4000}]})])
        selected = result['options'][0]
        self.assertEqual(selected['continuity']['interruption_hours'], 24)
        self.assertEqual(selected['override_effects'], [])

    def test_delivery_only_intervention_keeps_variable_consumption(self):
        result = compare_contingencies(self.inputs, [self.option({'delivery_hours': 10})])
        self.assertEqual(len(result['options'][0]['override_effects']), 1)
        self.assertEqual(result['options'][0]['continuity']['inventory_trace'][-1]['consumption_lph'], 5000)

    def test_consumption_only_intervention_keeps_unconfirmed_arrival(self):
        result = compare_contingencies(self.inputs, [self.option({'consumption_lph': 2000})])
        selected = result['options'][0]
        self.assertEqual(selected['continuity']['ignored_unconfirmed_deliveries'], 1)
        self.assertEqual(selected['continuity']['interruption_hours'], 0)
        self.assertEqual(len(selected['override_effects']), 1)
