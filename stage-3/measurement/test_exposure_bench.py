import unittest
from pathlib import Path

from exposure_bench import (baseline_plan, check_plan, closing_set, initial_state,
                            load_set, no_plan_loss, run_baseline, run_candidate,
                            single_addition, validate_scenario)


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

    def test_exploited_event_follows_initial_scan_on_its_event_day(self):
        scenario = {
            "name": "event-order", "days": 3, "slots": 0, "ecosystem": "wren",
            "teams": [{"team_id": "t1"}],
            "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 1,
                             "windows": [0], "packages": {"lib": "1.0.0"}}],
            "releases": {"lib": []}, "requirements": {},
            "advisories": [{"advisory_id": "A1", "package": "lib", "severity": 50,
                            "likelihood": 1, "exploited_day": 2,
                            "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}]}],
        }

        class RecordingClient:
            slowest = 0.0
            late = []

            def __init__(self):
                self.calls = []

            def call(self, method, path, token=None, body=None, key=None, timeout=1.0):
                self.calls.append((path, body))
                if path == "/_test/reset":
                    return 204, None
                if path == "/plans":
                    return 201, {"plan": {"upgrades": []}}
                if path.startswith("/deployments/") or path.endswith("/exploited"):
                    return 200, {}
                return 201, {}

        client = RecordingClient()
        _, error, _ = run_candidate(client, scenario, "event-order")
        self.assertIsNone(error)
        paths = [path for path, _ in client.calls]
        self.assertEqual(paths.count("/advisories/A1/exploited"), 1)
        self.assertLess(paths.index("/deployments/d1/scans"),
                        paths.index("/advisories/A1/exploited"))
        plan_indexes = [index for index, path in enumerate(paths) if path == "/plans"]
        self.assertGreater(paths.index("/advisories/A1/exploited"), plan_indexes[1])
        self.assertLess(paths.index("/advisories/A1/exploited"), plan_indexes[2])
        exploited = next(body for path, body in client.calls
                         if path == "/advisories/A1/exploited")
        self.assertEqual(exploited, {"day": 2})


if __name__ == "__main__":
    unittest.main()
