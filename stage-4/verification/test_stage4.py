"""Independent Stage 4 API verification, derived from stage-4.md only.
Run after starting the service: EXPOSURE_BASE_URL=http://127.0.0.1:8080 python3 verification/test_stage4.py -v
"""
import copy
import os
import pathlib
import socket
import subprocess
import time
import unittest
import urllib.error
import urllib.request
import uuid

from test_stage3 import Stage3, call, error_code


class Stage4(Stage3):
    maxDiff = None

    def setUp(self):
        self.ns = uuid.uuid4().hex[:12]
        self.deployments = []
        self.plan_day = 0
        self.other_token = "other-" + self.ns
        self.expect(call("POST", "/_test/reset", body={
            "teams": [{"team_id": "t1", "token": "team"},
                      {"team_id": "t2", "token": self.other_token}],
            "deployments": [
                {"deployment_id": "d1", "team_id": "t1", "criticality": 2, "windows": list(range(7))},
                {"deployment_id": "d2", "team_id": "t2", "criticality": 3, "windows": list(range(7))},
            ],
            "feed_token": "feed", "scanner_token": "scanner", "ops_token": "ops"}), 204)

    def fixture(self, day=1, severity=50):
        package = self.name()
        self.release(package, "1.0.0", day=0)
        self.release(package, "2.0.0", day=0)
        self.release(package, "3.0.0", day=0)
        self.scan("d1", [{"package": package, "version": "1.0.0"}], day)
        advisory_id = self.name("a")
        self.advisory(package, "1.0.0", "2.0.0", day=day, severity=severity, advisory_id=advisory_id)
        return package, advisory_id

    def row(self, advisory_id, query=""):
        rows = [row for row in self.exposures(query) if row["advisory_id"] == advisory_id]
        self.assertEqual(1, len(rows), rows)
        return rows[0]

    def acceptance(self, advisory_id, deployment="d1", day=1, until=40, role="ops", key=None):
        return call("POST", "/acceptances", role,
                    {"deployment_id": deployment, "advisory_id": advisory_id, "until": until, "day": day},
                    key or self.name("k"))

    def test_l1_l2_advisory_defaults_amendment_schema_and_idempotency(self):
        package, advisory_id = self.fixture()
        original = self.expect(call("GET", f"/advisories/{advisory_id}", "ops"), 200)["advisory"]
        self.assertIsNone(original["amended_day"])
        self.assertIsNone(original["withdrawn_day"])
        self.assertEqual(401, call("POST", f"/advisories/{advisory_id}/amendments", body={"day": 2, "severity": 80})[0])
        self.assertEqual(403, call("POST", f"/advisories/{advisory_id}/amendments", "ops", {"day": 2, "severity": 80})[0])
        invalid_bodies = [
            {"day": 2}, {"day": 2, "ranges": [], "severity": None},
            {"day": 2, "severity": -1}, {"day": 2, "severity": 101},
            {"day": 2, "severity": 1.5}, {"day": 2, "severity": True},
            {"day": 2, "ranges": [{"introduced": "bad", "fixed": "3.0.0"}]},
            {"day": 2, "ranges": "not-a-list"}, {"day": -1, "severity": 80},
        ]
        for body in invalid_bodies:
            with self.subTest(body=body):
                self.invalid(call("POST", f"/advisories/{advisory_id}/amendments", "feed", body, self.name("k")))
        key = self.name("amend")
        body = {"day": 2, "ranges": [{"introduced": "1.0.0", "fixed": "3.0.0"}], "severity": 85}
        first = call("POST", f"/advisories/{advisory_id}/amendments", "feed", body, key)
        self.assertEqual(200, first[0], first[2])
        amended = first[2]["advisory"]
        self.assertEqual(2, amended["amended_day"])
        self.assertEqual(85, amended["severity"])
        self.assertEqual(body["ranges"], amended["ranges"])
        self.assertIsNone(amended["withdrawn_day"])
        self.assertEqual(first, call("POST", f"/advisories/{advisory_id}/amendments", "feed", body, key))
        conflict = call("POST", f"/advisories/{advisory_id}/amendments", "feed", {**body, "severity": 84}, key)
        self.assertEqual(409, conflict[0], conflict[2])
        current = self.expect(call("GET", f"/advisories/{advisory_id}", "ops"), 200)["advisory"]
        self.assertEqual(amended, current)

    def test_l2_l3_withdrawal_idempotency_terminal_conflicts_and_exposure(self):
        _, advisory_id = self.fixture()
        key = self.name("withdraw")
        first = call("POST", f"/advisories/{advisory_id}/withdrawal", "feed", {"day": 4}, key)
        self.assertEqual(200, first[0], first[2])
        self.assertEqual(4, first[2]["advisory"]["withdrawn_day"])
        self.assertEqual(first, call("POST", f"/advisories/{advisory_id}/withdrawal", "feed", {"day": 4}, key))
        self.assertEqual(409, call("POST", f"/advisories/{advisory_id}/withdrawal", "feed", {"day": 5}, key)[0])
        for method, path, body in [
            ("POST", f"/advisories/{advisory_id}/withdrawal", {"day": 5}),
            ("POST", f"/advisories/{advisory_id}/amendments", {"day": 5, "severity": 90}),
            ("POST", f"/advisories/{advisory_id}/exploited", {"day": 5}),
        ]:
            with self.subTest(path=path):
                result = call(method, path, "feed", body, self.name("k"))
                self.assertEqual((409, "withdrawn"), (result[0], error_code(result[2])), result[2])
        self.assertTrue(self.row(advisory_id, "?as_of=3"))
        self.assertEqual([], [r for r in self.exposures("?as_of=4") if r["advisory_id"] == advisory_id])

    def test_l4_exploit_since_boundaries_validation_and_publication(self):
        _, advisory_id = self.fixture(day=5)
        for since in (-1, 6, 1.5, "4", True, [], {}):
            with self.subTest(since=since):
                self.invalid(call("POST", f"/advisories/{advisory_id}/exploited", "feed",
                                  {"day": 5, "since": since}, self.name("k")))
        early = call("POST", f"/advisories/{advisory_id}/exploited", "feed", {"day": 5, "since": 4}, self.name("k"))
        self.assertEqual((409, "before_publication"), (early[0], error_code(early[2])), early[2])
        made = self.expect(call("POST", f"/advisories/{advisory_id}/exploited", "feed",
                                {"day": 5, "since": 5}, self.name("k")), 200)
        self.assertEqual(5, made["advisory"]["exploited_day"])

    def test_l4_exploit_since_zero_and_default_flag_day(self):
        _, first = self.fixture(day=0)
        made = self.expect(call("POST", f"/advisories/{first}/exploited", "feed", {"day": 0, "since": 0}, self.name("k")), 200)
        self.assertEqual(0, made["advisory"]["exploited_day"])
        _, second = self.fixture(day=0)
        made = self.expect(call("POST", f"/advisories/{second}/exploited", "feed", {"day": 0}, self.name("k")), 200)
        self.assertEqual(0, made["advisory"]["exploited_day"])

    def test_l5_moment_ranges_opened_day_and_severity_on_day_read(self):
        package, advisory_id = self.fixture(day=1, severity=50)
        self.expect(call("POST", f"/advisories/{advisory_id}/amendments", "feed",
                         {"day": 5, "ranges": [{"introduced": "1.0.0", "fixed": "1.5.0"}], "severity": 90}, self.name("k")), 200)
        self.expect(call("POST", "/deployments/d1/changes", "ops",
                         {"day": 6, "criticality": 2, "windows": list(range(7))}, self.name("k")), 200)
        before = self.row(advisory_id, "?as_of=4")
        self.assertEqual(1, before["opened_day"])
        self.assertEqual(91, before["fix_by"])
        after = self.row(advisory_id, "?as_of=5")
        self.assertEqual(1, after["opened_day"])
        self.assertEqual(8, after["fix_by"])
        self.scan("d1", [{"package": package, "version": "2.0.0"}], 6)
        self.assertTrue(self.row(advisory_id, "?as_of=5"))
        self.assertEqual([], [r for r in self.exposures("?as_of=6") if r["advisory_id"] == advisory_id])

    def test_l5_same_day_amendments_use_acceptance_order(self):
        _, advisory_id = self.fixture(day=1)
        self.expect(call("POST", f"/advisories/{advisory_id}/amendments", "feed", {"day": 3, "severity": 60}, self.name("k")), 200)
        last = self.expect(call("POST", f"/advisories/{advisory_id}/amendments", "feed", {"day": 3, "severity": 85}, self.name("k")), 200)
        self.assertEqual(85, last["advisory"]["severity"])
        self.assertEqual(3, last["advisory"]["amended_day"])
        current = self.expect(call("GET", f"/advisories/{advisory_id}", "ops"), 200)["advisory"]
        self.assertEqual(85, current["severity"])

    def test_l6_late_scan_fourteen_day_boundary_and_stale_other_request(self):
        package, _ = self.fixture(day=1)
        self.scan("d1", [{"package": package, "version": "2.0.0"}], 20)
        late = self.scan("d1", [{"package": package, "version": "1.0.0"}], 6)
        self.assertEqual(20, late["last_scan_day"])
        stale = call("POST", "/deployments/d1/scans", "scanner",
                     {"day": 5, "packages": [{"package": package, "version": "1.0.0"}]}, self.name("k"))
        self.assertEqual((409, "stale_time"), (stale[0], error_code(stale[2])), stale[2])
        other = call("POST", "/advisories", "feed", {"advisory_id": self.name("a"), "package": package,
            "day": 19, "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}], "severity": 50, "likelihood": 100}, self.name("k"))
        self.assertEqual((409, "stale_time"), (other[0], error_code(other[2])), other[2])

    def test_l5_l6_lower_scan_changes_only_until_later_scan(self):
        package, advisory_id = self.fixture(day=1)
        self.scan("d1", [{"package": package, "version": "2.0.0"}], 20)
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 6)
        self.assertEqual("1.0.0", self.row(advisory_id, "?as_of=6")["version"])
        self.assertEqual("1.0.0", self.row(advisory_id, "?as_of=19")["version"])
        self.assertEqual([], [r for r in self.exposures("?as_of=20") if r["advisory_id"] == advisory_id])
        deployment = self.expect(call("GET", "/deployments/d1?as_of=20", "ops"), 200)["deployment"]
        self.assertEqual(20, deployment["last_scan_day"])

    def test_l7_known_validation_and_imported_floor_basics(self):
        for path in ("/exposures?known=0", "/summary?known=0", "/exposures?as_of=0&known=bad",
                     "/exposures?as_of=1&known=0", "/summary?as_of=1&known=2",
                     "/exposures?as_of=bad&known=bad", "/summary?as_of=-1&known=-2"):
            with self.subTest(path=path):
                self.invalid(call("GET", path, "ops"))

    def test_l5_l7_known_reconstruction_excludes_requests_after_cutoff(self):
        package, advisory_id = self.fixture(day=1)
        self.release(package, "1.5.0", day=1)
        self.scan("d1", [{"package": package, "version": "2.0.0"}], 20)
        self.scan("d1", [{"package": package, "version": "1.5.0"}], 6)
        current = self.row(advisory_id, "?as_of=10")
        self.assertEqual("1.5.0", current["version"])
        known_early = self.expect(call("GET", "/exposures?as_of=10&known=10", "ops"), 200)["exposures"]
        self.assertEqual("1.0.0", [r for r in known_early if r["advisory_id"] == advisory_id][0]["version"])
        known_late = self.row(advisory_id, "?as_of=10&known=20")
        self.assertEqual("1.5.0", known_late["version"])
        summary = self.expect(call("GET", "/summary?as_of=10&known=10", "ops"), 200)
        self.assertEqual(1, summary["open_exposures"])

    def test_l8_acceptance_auth_ownership_validation_and_not_exposed(self):
        _, advisory_id = self.fixture(day=1)
        body = {"deployment_id": "d1", "advisory_id": advisory_id, "until": 40, "day": 1}
        self.assertEqual(401, call("POST", "/acceptances", body=body)[0])
        for role in ("feed", "scanner"):
            self.assertEqual(403, call("POST", "/acceptances", role, body, self.name("k"))[0])
        hidden = call("POST", "/acceptances", token=self.other_token, body=body, key=self.name("k"))
        self.assertEqual((404, "not_found"), (hidden[0], error_code(hidden[2])), hidden[2])
        missing = self.acceptance(advisory_id, deployment="missing")
        self.assertEqual((404, "not_found"), (missing[0], error_code(missing[2])), missing[2])
        not_exposed = self.acceptance(advisory_id, deployment="d2")
        self.assertEqual((409, "not_exposed"), (not_exposed[0], error_code(not_exposed[2])), not_exposed[2])
        for invalid_body in ({"deployment_id": "d1", "advisory_id": advisory_id, "until": 0, "day": 1},
                             {"deployment_id": "d1", "advisory_id": advisory_id, "until": True, "day": 1},
                             {"deployment_id": "d1", "advisory_id": advisory_id, "until": 1.5, "day": 1},
                             {"deployment_id": "d1", "advisory_id": advisory_id, "until": 2}):
            with self.subTest(body=invalid_body):
                self.invalid(call("POST", "/acceptances", "ops", invalid_body, self.name("k")))
        unknown = self.acceptance(self.name("unknown"))
        self.assertEqual((409, "not_exposed"), (unknown[0], error_code(unknown[2])), unknown[2])
        made = self.expect(call("POST", "/acceptances", "team", body, self.name("k")), 201)
        self.assertEqual({"deployment_id": "d1", "advisory_id": advisory_id, "from": 1, "until": 40}, made["acceptance"])

    def test_l8_acceptance_idempotency_and_closed_exposure_conflict(self):
        package, advisory_id = self.fixture(day=1)
        key = self.name("accept")
        body = {"deployment_id": "d1", "advisory_id": advisory_id, "until": 4, "day": 1}
        first = call("POST", "/acceptances", "ops", body, key)
        self.assertEqual(201, first[0], first[2])
        self.assertEqual(first, call("POST", "/acceptances", "ops", body, key))
        self.assertEqual(409, call("POST", "/acceptances", "ops", {**body, "until": 5}, key)[0])
        self.scan("d1", [{"package": package, "version": "2.0.0"}], 2)
        closed = self.acceptance(advisory_id, day=2, until=3)
        self.assertEqual((409, "not_exposed"), (closed[0], error_code(closed[2])), closed[2])

    def test_l9_accepted_interval_overlap_weight_and_overdue(self):
        _, advisory_id = self.fixture(day=1, severity=90)
        self.expect(self.acceptance(advisory_id, day=1, until=2), 201)
        self.expect(self.acceptance(advisory_id, day=2, until=4), 201)
        self.expect(self.acceptance(advisory_id, day=3, until=8), 201)
        self.expect(call("POST", "/deployments/d1/changes", "ops",
                         {"day": 9, "criticality": 2, "windows": list(range(7))}, self.name("k")), 200)
        before = self.row(advisory_id, "?as_of=1")
        self.assertEqual(2, before["accepted_until"])
        for day, accepted_until in ((2, 4), (3, 8), (4, 8), (5, 8), (8, 8)):
            with self.subTest(day=day):
                row = self.row(advisory_id, f"?as_of={day}")
                self.assertEqual(accepted_until, row["accepted_until"])
                self.assertFalse(row["overdue"])
                summary = self.expect(call("GET", f"/summary?as_of={day}", "ops"), 200)
                self.assertEqual(0, summary["risk"])
        expired = self.row(advisory_id, "?as_of=9")
        self.assertIsNone(expired["accepted_until"])
        self.assertTrue(expired["overdue"])
        self.assertEqual(900, self.expect(call("GET", "/summary?as_of=9", "ops"), 200)["risk"])

    def test_l9_accepted_exposure_past_fix_by_is_not_overdue(self):
        _, advisory_id = self.fixture(day=1, severity=90)
        self.expect(self.acceptance(advisory_id, day=2, until=12), 201)
        self.expect(call("POST", "/deployments/d1/changes", "ops",
                         {"day": 13, "criticality": 2, "windows": list(range(7))}, self.name("k")), 200)
        accepted = self.row(advisory_id, "?as_of=10")
        self.assertEqual(8, accepted["fix_by"])
        self.assertEqual(12, accepted["accepted_until"])
        self.assertFalse(accepted["overdue"])
        expired = self.row(advisory_id, "?as_of=13")
        self.assertIsNone(expired["accepted_until"])
        self.assertTrue(expired["overdue"])

    def test_l9_l12_accepted_open_exposure_omitted_from_plan_until_expiry(self):
        package, advisory_id = self.fixture(day=1)
        self.expect(self.acceptance(advisory_id, day=2, until=3), 201)
        self.assertEqual([], [u for u in self.plan(day=2, slots=5) if u["deployment_id"] == "d1"])
        selected = [u for u in self.plan(day=4, slots=5) if u["deployment_id"] == "d1"]
        self.assertEqual({(package, "2.0.0")}, {(u["package"], u["version"]) for u in selected})

    def test_l10_failed_upgrade_leaves_deployment_unchanged_and_repeat_scan_has_no_delta(self):
        package, advisory_id = self.fixture(day=1)
        upgrades = self.plan(day=2, slots=5)
        self.assertTrue(any(u["deployment_id"] == "d1" for u in upgrades))
        before = self.expect(call("GET", "/deployments/d1", "ops"), 200)["deployment"]
        self.assertEqual("1.0.0", before["packages"][0]["version"])
        scan = self.scan("d1", [{"package": package, "version": "1.0.0"}], 2)
        self.assertEqual("1.0.0", scan["packages"][0]["version"])
        self.assertTrue(self.row(advisory_id, "?as_of=2"))
        for key in ("changes", "changed", "added", "removed", "upgraded"):
            if key in scan:
                self.assertFalse(scan[key], (key, scan[key]))

    def start_stage3(self):
        repo = pathlib.Path(__file__).resolve().parents[2]
        data_dir = repo / ".scratch" / "verifier" / ("s4-import-" + uuid.uuid4().hex[:12])
        data_dir.mkdir(parents=True, exist_ok=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        process = subprocess.Popen(["node", str(repo / "stage-3" / "server.js")],
            env=dict(os.environ, PORT=str(port), DATA_DIR=str(data_dir)),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(base + "/health", timeout=1) as response:
                    if response.status == 200:
                        return base, process
            except (OSError, urllib.error.URLError):
                time.sleep(0.05)
        process.terminate()
        process.wait(timeout=5)
        self.fail("stage-3 service did not become healthy")

    def test_l11_stage3_import_replay_no_synthetic_history_and_floors(self):
        base, process = self.start_stage3()
        try:
            self.expect(call("POST", "/_test/reset", body={
                "teams": [{"team_id": "t1", "token": "team"}],
                "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 2, "windows": list(range(7))}],
                "feed_token": "feed", "scanner_token": "scanner", "ops_token": "ops"}, base=base), 204)
            replay_key = self.name("replay")
            replay_body = {"package": "p", "version": "1.0.0", "day": 0}
            original = call("POST", "/releases", "feed", replay_body, replay_key, base=base)
            self.assertEqual(201, original[0], original[2])
            self.expect(call("POST", "/releases", "feed", {"package": "p", "version": "2.0.0", "day": 0}, self.name("k"), base=base), 201)
            self.expect(call("POST", "/deployments/d1/scans", "scanner", {"day": 5,
                "packages": [{"package": "p", "version": "1.0.0"}]}, self.name("k"), base=base), 200)
            advisory_body = {"advisory_id": "A1", "package": "p", "day": 5,
                "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}], "severity": 50, "likelihood": 100}
            self.expect(call("POST", "/advisories", "feed", advisory_body, self.name("k"), base=base), 201)
            self.expect(call("POST", "/deployments/d1/changes", "ops",
                             {"day": 20, "criticality": 2, "windows": list(range(7))}, self.name("k"), base=base), 200)
            document = self.expect(call("GET", "/_test/export", base=base), 200)
            quarter = document.get("quarter")
            self.assertEqual(204, call("POST", "/_test/import", body=document)[0])
            replayed = call("POST", "/releases", "feed", replay_body, replay_key)
            self.assertEqual(original, replayed)
            advisory = self.expect(call("GET", "/advisories/A1", "ops"), 200)["advisory"]
            self.assertIsNone(advisory["amended_day"])
            self.assertIsNone(advisory["withdrawn_day"])
            row = self.row("A1", "?as_of=5")
            self.assertIsNone(row["accepted_until"])
            after = self.expect(call("GET", "/_test/export"), 200)
            if quarter is not None:
                self.assertEqual(quarter, after.get("quarter"))
            stale = call("POST", "/deployments/d1/scans", "scanner", {"day": 4,
                "packages": [{"package": "p", "version": "1.0.0"}]}, self.name("k"))
            self.assertEqual((409, "stale_time"), (stale[0], error_code(stale[2])), stale[2])
            below_floor = call("POST", "/deployments/d1/scans", "scanner", {"day": 10,
                "packages": [{"package": "p", "version": "1.0.0"}]}, self.name("k"))
            self.assertEqual((409, "stale_time"), (below_floor[0], error_code(below_floor[2])), below_floor[2])
            self.expect(call("POST", "/deployments/d1/scans", "scanner", {"day": 20,
                "packages": [{"package": "p", "version": "1.0.0"}]}, self.name("k")), 200)
            self.invalid(call("GET", "/exposures?as_of=5&known=4", "ops"))
            self.invalid(call("GET", "/exposures?as_of=5&known=5", "ops"))
            self.invalid(call("GET", "/exposures?as_of=5&known=10", "ops"))
            self.invalid(call("GET", "/exposures?as_of=5&known=19", "ops"))
            self.assertEqual(200, call("GET", "/exposures?as_of=5&known=20", "ops")[0])
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l1_l5_l6_late_scan_survives_later_release_replay(self):
        package = self.name("p")
        self.release(package, "1.0.0", day=10)
        response = self.expect(call("POST", "/deployments/d1/scans", "scanner", {
            "day": 5, "packages": [{"package": package, "version": "1.0.0"}]},
            self.name("k")), 200)["deployment"]
        self.assertEqual(1, len(response["packages"]))
        self.assertEqual((package, "1.0.0"),
                         (response["packages"][0]["package"], response["packages"][0]["version"]))
        self.assertEqual(5, response["last_scan_day"])
        current = self.expect(call("GET", "/deployments/d1", "ops"), 200)["deployment"]
        historical = self.expect(call("GET", "/deployments/d1?as_of=5", "ops"), 200)["deployment"]
        for deployment in (current, historical):
            self.assertEqual(1, len(deployment["packages"]))
            self.assertEqual((package, "1.0.0"),
                (deployment["packages"][0]["package"], deployment["packages"][0]["version"]))
            self.assertEqual(5, deployment["last_scan_day"])

    def test_l1_stale_or_malformed_export_hash_rejected_without_state_change(self):
        before = self.expect(call("GET", "/_test/export"), 200)
        for label, mutate in (
            ("stale", lambda document: document.update(ops_token="attacker-ops")),
            ("malformed", lambda document: document.update(exportHash="not-a-hash")),
        ):
            with self.subTest(label=label):
                document = copy.deepcopy(before)
                mutate(document)
                self.invalid(call("POST", "/_test/import", body=document))
                self.assertEqual(before, self.expect(call("GET", "/_test/export"), 200))
                self.assertEqual(401, call("GET", "/summary", token="attacker-ops")[0])

    def test_l13_day0_plan_upgrade_has_exact_plain_schema(self):
        package, _ = self.fixture(day=0)
        upgrades = self.plan(day=0, slots=1)
        self.assertEqual([{"deployment_id": "d1", "ecosystem": "plain",
                           "package": package, "version": "2.0.0"}], upgrades)

    def test_l13_planner_finds_compatible_two_upgrade_closing_bundle(self):
        self.release("lib", "1.0.0")
        self.release("app", "1.0.0", requires=[
            {"package": "lib", "range": {"introduced": None, "fixed": "2.0.0"}}])
        for patch in range(71):
            self.release("lib", f"2.0.{patch}")
        self.release("app", "2.0.0", requires=[
            {"package": "lib", "range": {"introduced": "2.0.70", "fixed": "2.0.71"}}])
        self.scan("d1", [
            {"package": "lib", "version": "1.0.0"},
            {"package": "app", "version": "1.0.0"}], day=0)
        self.advisory("lib", "1.0.0", "2.0.0", day=0, advisory_id="lib-a")

        upgrades = self.plan(day=1, slots=2)
        self.assertEqual(2, len(upgrades), upgrades)
        self.assertEqual({("app", "2.0.0"), ("lib", "2.0.70")},
                         {(upgrade["package"], upgrade["version"]) for upgrade in upgrades})
        self.assertEqual({"d1"}, {upgrade["deployment_id"] for upgrade in upgrades})
        self.scan("d1", [
            {"package": "app", "version": "2.0.0"},
            {"package": "lib", "version": "2.0.70"}], day=1)
        self.assertEqual([], [row for row in self.exposures("?as_of=1")
                              if row["advisory_id"] == "lib-a"])

    def test_l13_default_size_quarters_meet_request_limit(self):
        world_dir = os.environ.get("EXPOSURE_WORLD_DIR",
            "/workspaces/starfield-buildathon-2026/challenges/exposure/test")
        import sys
        sys.path.insert(0, world_dir)
        import world_4
        for profile in world_4.PROFILES:
            with self.subTest(profile=profile):
                quarter = world_4.make_quarter(7, profile=profile)
                self.assertEqual(200, len(quarter["reset"]["deployments"]))
                self.assertGreaterEqual(sum(len(day["advisories"]) for day in quarter["days"]), 400)
                self.assertEqual(90, len(quarter["days"]))
                http = world_4.Http(os.environ["EXPOSURE_BASE_URL"], limit=1)
                played = world_4.World(quarter, http, 4)
                played.play()
                world_4.audit(played)
                self.assertLessEqual(http.slowest, 1)

    def test_l13_stage4_is_self_contained(self):
        stage = pathlib.Path(__file__).resolve().parents[1]
        self.assertTrue((stage / "Dockerfile").is_file())
        self.assertTrue((stage / "RUN.md").is_file())
        self.assertTrue((stage / "server.js").is_file())
        self.assertEqual(200, call("GET", "/health")[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
