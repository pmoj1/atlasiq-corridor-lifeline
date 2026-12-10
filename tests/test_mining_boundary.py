"""Snapshot thresholds after simultaneous inventory and burn events."""
import unittest
from corridor_lifeline.mining import calculate_continuity


class MiningBoundaryTests(unittest.TestCase):
    def calculate(self, **changes):
        inputs = dict(fuel_l=0, reserve_l=1, consumption_lph=1,
                      delivery_hours=0, delivery_l=0, horizon_hours=0,
                      downtime_cost_audph=1)
        inputs.update(changes)
        return calculate_continuity(inputs)

    def test_empty_snapshot_has_reached_thresholds_without_duration_cost(self):
        result = self.calculate()
        self.assertEqual(result['hours_to_reserve'], 0)
        self.assertEqual(result['reserve_breach_hours'], 0)
        self.assertEqual(result['hours_to_physical_depletion'], 0)
        self.assertEqual(result['interruption_hours'], 0)
        self.assertEqual(result['exposure_aud'], 0)

    def test_time_zero_delivery_precedes_threshold_evaluation(self):
        result = self.calculate(delivery_l=2)
        self.assertIsNone(result['hours_to_reserve'])
        self.assertIsNone(result['hours_to_physical_depletion'])
        self.assertEqual(result['fuel_at_horizon_l'], 2)

    def test_capacity_applies_before_snapshot_threshold(self):
        for capacity, reserve_time, physical_time in ((0, 0, 0), (1, 0, None), (2, None, None)):
            with self.subTest(capacity=capacity):
                result = self.calculate(delivery_l=3, capacity_l=capacity)
                self.assertEqual(result['hours_to_reserve'], reserve_time)
                self.assertEqual(result['hours_to_physical_depletion'], physical_time)
                self.assertEqual(result['capacity_overflow_l'], 3-capacity)

    def test_unconfirmed_time_zero_delivery_does_not_refill(self):
        result = self.calculate(deliveries=[dict(hours=0, quantity_l=2, confirmed=False)])
        self.assertEqual(result['hours_to_physical_depletion'], 0)
        self.assertEqual(result['ignored_unconfirmed_deliveries'], 1)

    def test_zero_effective_burn_preserves_null_thresholds(self):
        for changes in (dict(consumption_lph=0), dict(burn_schedule=[dict(hours=0, consumption_lph=0)])):
            with self.subTest(changes=changes):
                result = self.calculate(**changes)
                self.assertIsNone(result['hours_to_reserve'])
                self.assertIsNone(result['hours_to_physical_depletion'])

    def test_time_zero_positive_burn_change_is_effective(self):
        result = self.calculate(consumption_lph=0, burn_schedule=[dict(hours=0, consumption_lph=2)])
        self.assertEqual(result['hours_to_reserve'], 0)
        self.assertEqual(result['hours_to_physical_depletion'], 0)

    def test_preserve_reserve_does_not_call_nonempty_stock_physically_empty(self):
        for fuel in (0.5, 1):
            with self.subTest(fuel=fuel):
                result = self.calculate(fuel_l=fuel, preserve_reserve=True)
                self.assertEqual(result['hours_to_reserve'], 0)
                self.assertIsNone(result['hours_to_physical_depletion'])

    def test_exact_horizon_thresholds_and_later_positive_burn(self):
        result = self.calculate(fuel_l=2, horizon_hours=2, delivery_hours=3)
        self.assertEqual(result['hours_to_reserve'], 1)
        self.assertEqual(result['hours_to_physical_depletion'], 2)
        result = self.calculate(consumption_lph=0, horizon_hours=2,
                                burn_schedule=[dict(hours=2, consumption_lph=1)])
        self.assertEqual(result['hours_to_reserve'], 2)
        self.assertEqual(result['hours_to_physical_depletion'], 2)
