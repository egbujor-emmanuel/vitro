import unittest
from pathlib import Path

from exposure_bench import (baseline_plan, initial_state, load_set, no_plan_loss,
                            run_baseline, validate_scenario)


PUBLIC = Path(__file__).parent / "scenarios" / "public.json"


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.scenarios = load_set(PUBLIC)

    def test_fixed_public_losses_and_bounds(self):
        self.assertEqual([run_baseline(s) for s in self.scenarios], [0, 150, 0, 0, 0])
        for scenario in self.scenarios:
            validate_scenario(scenario)

    def test_starting_policy_uses_oldest_release_for_ranked_advisory(self):
        state = initial_state(self.scenarios[1])
        self.assertEqual(baseline_plan(state, 0, 4), [
            {"deployment_id": "d1", "package": "libz", "version": "1.1.0"}
        ])

    def test_total_loss_penalty_exceeds_baseline(self):
        for scenario in self.scenarios:
            self.assertGreater(no_plan_loss(scenario), run_baseline(scenario))


if __name__ == "__main__":
    unittest.main()
