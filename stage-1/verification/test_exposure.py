import unittest

from common import APITest, covers


class ExposureAndPlanTests(APITest):
    def prepare(self, deployment="d1", package="libz", current="1.0.0", fixed="1.2.0",
                severity=75, windows=None):
        self.release(package, current, 0)
        self.release(package, fixed, 0)
        self.scan(deployment, [{"package": package, "version": current}], 1)
        self.advisory("A1", package, [{"introduced": current, "fixed": fixed}], severity, 120, 2)

    @covers("L2", "L16", "L19")
    def test_latest_scan_alone_changes_running_and_plan_does_not(self):
        self.prepare()
        plan = self.plan(day=7, slots=1)
        self.assertEqual("1.2.0", plan[1]["plan"]["upgrades"][0]["version"])
        deployment = self.deployment()
        self.assertEqual([{"package": "libz", "version": "1.0.0"}], deployment["packages"])
        self.scan(day=8, packages=[])
        self.assertEqual([], self.deployment()["packages"])
        self.assertEqual(8, self.deployment()["last_scan_day"])
        self.assertEqual([], self.exposures()["exposures"])

    @covers("L3", "L16")
    def test_exposure_exact_range_bounds_and_scan_replacement(self):
        for version in ("0.9.0", "1.0.0", "1.1.0", "1.2.0"):
            self.release(version=version)
        self.scan(day=1, packages=[{"package": "libz", "version": "1.0.0"}])
        self.advisory(ranges=[{"introduced": "1.0.0", "fixed": "1.2.0"}], day=2)
        self.assertEqual(1, len(self.exposures()["exposures"]))
        self.scan(day=3, packages=[{"package": "libz", "version": "1.2.0"}])
        self.assertEqual([], self.exposures()["exposures"])
        self.scan(day=4, packages=[{"package": "libz", "version": "0.9.0"}])
        self.assertEqual([], self.exposures()["exposures"])
        self.scan(day=5, packages=[{"package": "libz", "version": "1.1.0"}])
        exposure = self.exposures()["exposures"][0]
        self.assertEqual(5, exposure["opened_day"])
        self.scan(day=6, packages=[])
        self.assertEqual([], self.exposures()["exposures"])

    @covers("L4", "L8", "L19")
    def test_plan_day_windows_slots_and_one_per_deployment_package(self):
        self.prepare()
        self.advisory("A2", "libz", [{"introduced": None, "fixed": "1.2.0"}], 90, 100, 2)
        one = self.plan(day=7, slots=10)
        upgrades = one[1]["plan"]["upgrades"]
        self.assertEqual(1, len(upgrades))
        outside = self.plan(day=8, slots=10)
        self.assertEqual([], outside[1]["plan"]["upgrades"])
        self.assertEqual({"deployment_id": "d1", "package": "libz", "version": "1.2.0"}, upgrades[0])
        zero = self.post("/plans", {"day": 14, "slots": 0}, "ops-secret")
        self.assertEqual([], self.assert_status(zero, 201)["plan"]["upgrades"])

    @covers("L4", "L5", "L19")
    def test_plan_fills_slots_only_with_allowed_exposure_closing_upgrades(self):
        self.reset({"teams": [{"team_id": "t1", "token": "t1-secret"}],
            "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0]}],
            "feed_token": "feed-secret", "scanner_token": "scan-secret", "ops_token": "ops-secret"})
        for package in ("a", "b"):
            self.release(package, "1.0.0")
            self.release(package, "1.0.1")  # still vulnerable
            self.release(package, "1.1.0")  # closes
            self.advisory(package.upper(), package,
                          [{"introduced": "1.0.0", "fixed": "1.1.0"}], day=0)
        self.scan(day=1, packages=[{"package": "a", "version": "1.0.0"},
                                   {"package": "b", "version": "1.0.0"}])
        plan = self.plan(day=7, slots=2)[1]["plan"]
        self.assertEqual(2, len(plan["upgrades"]))
        for upgrade in plan["upgrades"]:
            self.assertEqual("1.1.0", upgrade["version"])
        second = self.plan(day=14, slots=5)[1]["plan"]
        self.assertEqual(2, len(second["upgrades"]))

    @covers("L4", "L6", "L16", "L17", "L19")
    def test_change_never_moves_open_fix_by(self):
        self.prepare(severity=75)
        original = self.exposures()["exposures"][0]
        self.assertEqual(32, original["fix_by"])
        changed = self.post("/deployments/d1/changes",
                            {"day": 3, "criticality": 5, "windows": [1]}, "ops-secret")
        self.assertEqual(5, self.assert_status(changed, 200)["deployment"]["criticality"])
        self.post("/advisories/A1/exploited", {"day": 4}, "feed-secret", expected=200)
        after = self.exposures()["exposures"][0]
        self.assertEqual(32, after["fix_by"])
        self.assertTrue(after["exploited"])
        disabled = self.plan(day=7, slots=1)[1]["plan"]
        self.assertEqual([], disabled["upgrades"])
        enabled = self.plan(day=8, slots=1)[1]["plan"]
        self.assertEqual(1, len(enabled["upgrades"]))

    @covers("L9", "L19")
    def test_numeric_version_comparison_and_exposure_closing_choice(self):
        for version in ("1.9.0", "1.9.1", "1.10.0"):
            self.release(version=version)
        self.scan(day=1, packages=[{"package": "libz", "version": "1.9.0"}])
        self.advisory(ranges=[{"introduced": "1.0.0", "fixed": "1.10.0"}], day=2)
        plan = self.plan(day=7, slots=1)[1]["plan"]
        self.assertEqual("1.10.0", plan["upgrades"][0]["version"])

    @covers("L3", "L15", "L19")
    def test_multiple_ranges_exposure_and_upgrade_must_leave_every_range(self):
        for version in ("0.5.0", "1.0.0", "1.5.0", "2.5.0", "3.0.0"):
            self.release(version=version)
        self.scan(day=1, packages=[{"package": "libz", "version": "1.5.0"}])
        self.advisory(ranges=[{"introduced": "1.0.0", "fixed": "2.0.0"},
                              {"introduced": "2.5.0", "fixed": "3.0.0"}], day=2)
        self.assertEqual(1, len(self.exposures()["exposures"]))
        plan = self.plan(day=7, slots=1)[1]["plan"]
        # 2.5.0 is newer but enters the second range; only 3.0.0 closes.
        self.assertEqual("3.0.0", plan["upgrades"][0]["version"])
        self.scan(day=8, packages=[{"package": "libz", "version": "2.5.0"}])
        self.assertEqual(1, len(self.exposures()["exposures"]))
        self.scan(day=9, packages=[{"package": "libz", "version": "3.0.0"}])
        self.assertEqual([], self.exposures()["exposures"])

    @covers("L16")
    def test_scan_validation_atomicity_order_and_null_scan_day(self):
        self.assertIsNone(self.deployment()["last_scan_day"])
        self.release("b", "1.0.0")
        self.release("a", "1.0.0")
        self.scan(day=2, packages=[{"package": "b", "version": "1.0.0"},
                                   {"package": "a", "version": "1.0.0"}])
        self.assertEqual(["a", "b"], [p["package"] for p in self.deployment()["packages"]])
        duplicate = self.post("/deployments/d1/scans", {"day": 3,
            "packages": [{"package": "a", "version": "1.0.0"},
                         {"package": "a", "version": "1.0.0"}]}, "scan-secret")
        self.assert_error(duplicate, 422, "validation_failed")
        self.assertEqual(2, self.deployment()["last_scan_day"])
        unknown = self.post("/deployments/d1/scans", {"day": 3, "packages": [
            {"package": "a", "version": "9.9.9"}]}, "scan-secret")
        self.assert_error(unknown, 409, "unknown_release")
        self.assertEqual(2, len(self.deployment()["packages"]))
        for body in ({"day": 3}, {"day": 3, "criticality": 6},
                     {"day": 3, "windows": []}, {"day": 3, "criticality": 4, "windows": [7]}):
            self.assert_error(self.post("/deployments/d1/changes", body, "ops-secret"),
                              422, "validation_failed")

    @covers("L17", "L20")
    def test_lifecycle_fix_by_tiers_exploited_overdue_and_reopen(self):
        tiers = (("A90", "a90", 90, 7), ("A70", "a70", 70, 30),
                 ("A40", "a40", 40, 90), ("A39", "a39", 39, 180))
        for advisory_id, package, severity, _ in tiers:
            self.release(package, "1.0.0")
            self.release(package, "2.0.0")
            self.advisory(advisory_id, package,
                          [{"introduced": "1.0.0", "fixed": "2.0.0"}], severity, 100, 0)
        self.scan(day=5, packages=[{"package": package, "version": "1.0.0"}
                                   for _, package, _, _ in tiers])
        exposures = {e["advisory_id"]: e for e in self.exposures()["exposures"]}
        for advisory_id, _, _, offset in tiers:
            self.assertEqual(5, exposures[advisory_id]["opened_day"])
            self.assertEqual(5 + offset, exposures[advisory_id]["fix_by"])
            self.assertEqual("1.0.0", exposures[advisory_id]["version"])
        self.scan(day=6, packages=[{"package": package,
                                    "version": "2.0.0" if advisory_id == "A90" else "1.0.0"}
                                   for advisory_id, package, _, _ in tiers])
        self.assertNotIn("A90", {e["advisory_id"] for e in self.exposures()["exposures"]})
        self.scan(day=7, packages=[{"package": package, "version": "1.0.0"}
                                   for _, package, _, _ in tiers])
        reopened = {e["advisory_id"]: e for e in self.exposures()["exposures"]}["A90"]
        self.assertEqual(7, reopened["opened_day"])
        self.assertEqual(14, reopened["fix_by"])
        self.post("/advisories/A90/exploited", {"day": 8}, "feed-secret", expected=200)
        self.release("time", "1.0.0", day=15)
        current = {e["advisory_id"]: e for e in self.exposures()["exposures"]}["A90"]
        self.assertTrue(current["exploited"])
        self.assertTrue(current["overdue"])

    @covers("L18")
    def test_exposure_authorization_order_filter_pagination_and_validation(self):
        self.reset({"teams": [{"team_id": "t1", "token": "t1-secret"},
                              {"team_id": "t2", "token": "t2-secret"}],
            "deployments": [{"deployment_id": "d2", "team_id": "t2", "criticality": 2, "windows": [0]},
                            {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0]}],
            "feed_token": "feed-secret", "scanner_token": "scan-secret", "ops_token": "ops-secret"})
        self.release()
        self.advisory("A2", day=0)
        self.advisory("A1", day=0)
        self.scan("d2", day=1)
        self.scan("d1", day=1)
        all_body = self.exposures()
        self.assertEqual([("d1", "A1"), ("d1", "A2"), ("d2", "A1"), ("d2", "A2")],
                         [(e["deployment_id"], e["advisory_id"]) for e in all_body["exposures"]])
        self.assertFalse(all_body["has_more"])
        team = self.exposures("t1-secret")
        self.assertEqual({"d1"}, {e["deployment_id"] for e in team["exposures"]})
        page = self.exposures(query="?limit=1")
        self.assertEqual(1, len(page["exposures"]))
        self.assertTrue(page["has_more"])
        page2 = self.exposures(query="?limit=1&after=d1/A1")
        self.assertEqual("A2", page2["exposures"][0]["advisory_id"])
        filtered = self.exposures(query="?deployment_id=d2")
        self.assertEqual({"d2"}, {e["deployment_id"] for e in filtered["exposures"]})
        for query in ("?limit=0", "?limit=501", "?limit=1.5", "?after=bad",
                      "?after=a/b/c", "?deployment_id=missing"):
            response = self.request("GET", "/exposures" + query, token="ops-secret")
            expected = 404 if "missing" in query else 422
            self.assert_error(response, expected, "not_found" if expected == 404 else "validation_failed")

    @covers("L19")
    def test_plan_slots_validation_duplicate_and_no_running_mutation(self):
        for slots in (-1, 1001, 1.0, True, "1", None):
            body = {"day": 0, "slots": slots}
            self.assert_error(self.post("/plans", body, "ops-secret"), 422, "validation_failed")
        self.prepare()
        response = self.plan(day=7, slots=1)
        self.assertEqual({"day": 7, "slots": 1},
                         {k: response[1]["plan"][k] for k in ("day", "slots")})
        duplicate = self.post("/plans", {"day": 7, "slots": 2}, "ops-secret")
        self.assert_error(duplicate, 409, "already_planned")
        self.assertEqual("1.0.0", self.deployment()["packages"][0]["version"])

    @covers("L20")
    def test_summary_exact_weights_current_criticality_and_counts(self):
        self.reset({"teams": [{"team_id": "t1", "token": "t1-secret"}],
            "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 2, "windows": [0]}],
            "feed_token": "feed-secret", "scanner_token": "scan-secret", "ops_token": "ops-secret"})
        for package, severity in (("a", 90), ("b", 50)):
            self.release(package, "1.0.0")
            self.advisory(package.upper(), package, [{"introduced": None, "fixed": None}],
                          severity, 100, 0)
        self.scan(day=0, packages=[{"package": "a", "version": "1.0.0"},
                                   {"package": "b", "version": "1.0.0"}])
        self.post("/advisories/A/exploited", {"day": 1}, "feed-secret", expected=200)
        self.post("/deployments/d1/changes", {"day": 2, "criticality": 5}, "ops-secret", expected=200)
        self.release("time", "1.0.0", day=8)
        summary = self.assert_status(self.request("GET", "/summary", token="ops-secret"), 200)
        self.assertEqual({"day": 8, "open_exposures": 2, "overdue": 1,
                          "exploited_open": 1, "risk": 5 * 90 * 10 * 5 + 5 * 50}, summary)


if __name__ == "__main__":
    unittest.main()
