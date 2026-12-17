import unittest
from pathlib import Path

from exposure_bench import (baseline_plan, check_plan, closing_set, initial_state,
                            load_set, no_plan_loss, run_baseline, single_addition,
                            validate_scenario)


PUBLIC = Path(__file__).parent / "scenarios" / "public.json"


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.scenarios = load_set(PUBLIC)

    def test_fixed_public_losses_and_bounds(self):
        self.assertEqual([run_baseline(s) for s in self.scenarios],
                         [0, 150, 0, 0, 0, 0, 0])
        for scenario in self.scenarios:
            validate_scenario(scenario)

    def test_starting_policy_uses_oldest_release_for_ranked_advisory(self):
        state = initial_state(self.scenarios[1])
        self.assertEqual(baseline_plan(state, 0, 4), [
            {"deployment_id": "d1", "ecosystem": "wren", "package": "libz", "version": "1.1.0"}
        ])

    def test_total_loss_penalty_exceeds_baseline(self):
        for scenario in self.scenarios:
            self.assertGreater(no_plan_loss(scenario), run_baseline(scenario))

    def test_no_single_upgrade_is_compatible_in_simultaneous_scenario(self):
        state = initial_state(self.scenarios[5])
        self.assertIsNone(single_addition(state, "d1", "A1", []))
        self.assertEqual(baseline_plan(state, 0, 3), [
            {"deployment_id": "d1", "ecosystem": "wren", "package": "api", "version": "2.0.0"},
            {"deployment_id": "d1", "ecosystem": "wren", "package": "libz", "version": "1.1.0"},
            {"deployment_id": "d1", "ecosystem": "wren", "package": "worker", "version": "2.0.0"},
        ])

    def test_rule_four_requires_closing_set(self):
        state = initial_state(self.scenarios[6])
        additions = closing_set(state, "d1", "A1", [], 2)
        self.assertEqual(additions, [
            {"deployment_id": "d1", "ecosystem": "wren", "package": "api", "version": "2.0.0"},
            {"deployment_id": "d1", "ecosystem": "wren", "package": "libz", "version": "1.1.0"},
        ])
        self.assertEqual(check_plan(state, self.scenarios[6], 0, []),
                         "underfilled while an exposure-closing upgrade set remains")
        self.assertEqual(check_plan(state, self.scenarios[6], 0, additions), None)

    def test_simultaneous_rule_three_rejects_partial_upgrade(self):
        state = initial_state(self.scenarios[6])
        partial = [{"deployment_id": "d1", "ecosystem": "wren", "package": "libz", "version": "1.1.0"}]
        self.assertEqual(check_plan(state, self.scenarios[6], 0, partial),
                         "requirement violation or invalid release upgrade")

    def test_non_plain_shared_release_uses_one_slot_across_deployments(self):
        scenario = self.scenarios[2]
        state = initial_state(scenario)
        upgrades = baseline_plan(state, 0, 1)
        self.assertEqual(len(upgrades), 2)
        self.assertEqual(check_plan(state, scenario, 0, upgrades), None)


if __name__ == "__main__":
    unittest.main()
