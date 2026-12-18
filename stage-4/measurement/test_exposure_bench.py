import unittest
from pathlib import Path

from exposure_bench import (baseline_plan, compare_version, initial_state, is_accepted,
                            load_set, no_plan_loss, quarter_loss, run_baseline,
                            validate_scenario)


PUBLIC = Path(__file__).parent / "scenarios" / "public.json"


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.scenarios = load_set(PUBLIC)

    def test_fixed_public_losses_and_bounds(self):
        self.assertEqual([run_baseline(s) for s in self.scenarios],
                         [0, 150, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0])
        for scenario in self.scenarios:
            validate_scenario(scenario)

    def test_starting_policy_uses_oldest_release_for_ranked_advisory(self):
        state = initial_state(self.scenarios[1])
        self.assertEqual(baseline_plan(state, 0, 4), [
            {"deployment_id": "d1", "ecosystem": "plain", "package": "libz", "version": "1.1.0"}
        ])

    def test_total_loss_penalty_exceeds_baseline(self):
        for scenario in self.scenarios:
            if no_plan_loss(scenario):
                self.assertGreater(no_plan_loss(scenario), run_baseline(scenario))

    def test_accepted_exposure_is_left_off_and_has_zero_weight(self):
        scenario = next(s for s in self.scenarios if s["name"] == "accepted-plain-small")
        state = initial_state(scenario)
        self.assertTrue(is_accepted(state, "d1", "A1", 0))
        self.assertEqual(baseline_plan(state, 0, 1), [])
        self.assertEqual(quarter_loss(state, 0), 0)
        self.assertEqual(no_plan_loss(scenario), 0)

    def test_ecosystem_version_order(self):
        self.assertLess(compare_version("1.0.0-rc.1", "1.0.0", "wren"), 0)
        self.assertLess(compare_version("2.0rc1", "2.0", "heron"), 0)
        self.assertLess(compare_version("1.2~rc1", "1.2", "crane"), 0)
        self.assertGreater(compare_version("1!0.1", "2.0", "heron"), 0)
        self.assertGreater(compare_version("2:0.1", "1.9", "crane"), 0)


if __name__ == "__main__":
    unittest.main()
