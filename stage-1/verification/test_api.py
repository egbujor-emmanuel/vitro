import json
import unittest

from common import APITest, covers, NO_BODY


class RuntimeAndValidationTests(APITest):
    @covers("L1", "L7", "L23")
    def test_health_ready_without_authentication(self):
        status, _, elapsed = self.request("GET", "/health")
        self.assertEqual(200, status)
        self.assertLessEqual(elapsed, 1.0)

    @covers("L8")
    def test_day_type_stale_order_and_only_success_advances(self):
        for bad_day in (-1, 1.0, True, "1", None):
            response = self.post("/releases", {"package": "libz", "version": "1.0.0", "day": bad_day},
                                 "feed-secret", expected=422)
            self.assert_error(response, 422, "validation_failed")
        response = self.post("/deployments/d1/scans", {"day": 10, "packages": [
            {"package": "never-released", "version": "1.0.0"}]}, "scan-secret")
        self.assert_error(response, 409, "unknown_release")
        self.release(version="1.0.0", day=9)
        self.release(version="1.1.0", day=11)
        stale = self.post("/releases", {"package": "libz", "version": "1.2.0", "day": 10},
                          "feed-secret")
        self.assert_error(stale, 409, "stale_time")

    @covers("L8", "L21")
    def test_stale_refusal_and_replay_precedence(self):
        key = self.key("accepted")
        first = self.post("/releases", {"package": "libz", "version": "1.0.0", "day": 8},
                          "feed-secret", key=key)
        self.assert_status(first, 201)
        self.release(version="2.0.0", day=9)
        replay = self.post("/releases", {"package": "libz", "version": "1.0.0", "day": 8},
                           "feed-secret", key=key)
        self.assertEqual((first[0], first[1]), (replay[0], replay[1]))
        stale_key = self.key("stale-refusal")
        stale_body = {"package": "libz", "version": "3.0.0", "day": 7}
        stale = self.post("/releases", stale_body, "feed-secret", key=stale_key)
        self.assert_error(stale, 409, "stale_time")
        stale_replay = self.post("/releases", stale_body, "feed-secret", key=stale_key)
        self.assertEqual((stale[0], stale[1]), (stale_replay[0], stale_replay[1]))
        stale_changed = self.post("/releases", {"package": "libz", "version": "4.0.0", "day": 8},
                                  "feed-secret", key=stale_key)
        self.assert_error(stale_changed, 409, "idempotency_key_reuse")

    @covers("L9", "L14")
    def test_strict_version_syntax(self):
        invalid = ["", "1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03",
                   "+1.2.3", "1.2.3 ", " 1.2.3", "1.2.-3", "1.2.a",
                   "1234567890.0.0", 123, True, None]
        for version in invalid:
            with self.subTest(version=version):
                response = self.post("/releases", {"package": "libz", "version": version, "day": 0},
                                     "feed-secret")
                self.assert_error(response, 422, "validation_failed")
        self.release(version="0.0.0")
        self.release(version="999999999.999999999.999999999")

    @covers("L9")
    def test_name_and_id_grammars(self):
        for name in ("", "-bad", "Bad", "bad_name", "a" * 65, "a.b", None, 4):
            with self.subTest(name=name):
                response = self.post("/releases", {"package": name, "version": "1.0.0", "day": 0},
                                     "feed-secret")
                self.assert_error(response, 422, "validation_failed")
        for valid in ("a", "0", "a-b", "a" * 64):
            self.release(package=valid)
        base = {"teams": [{"team_id": "bad id", "token": "x"}],
                "deployments": [], "feed_token": "f", "scanner_token": "s", "ops_token": "o"}
        self.assert_error(self.reset(base, expected=422), 422, "validation_failed")

    @covers("L9", "L15")
    def test_range_validation(self):
        bad_ranges = [[], [{"introduced": "1.0.0", "fixed": "1.0.0"}],
                      [{"introduced": "2.0.0", "fixed": "1.0.0"}],
                      [{"introduced": None, "fixed": None}] * 11,
                      [{"introduced": "1.0.0"}], [{"fixed": "1.0.0", "unknown": None}]]
        for ranges in bad_ranges:
            with self.subTest(ranges=ranges):
                response = self.post("/advisories", {"advisory_id": "A", "package": "p",
                    "ranges": ranges, "severity": 50, "likelihood": 0, "day": 0}, "feed-secret")
                self.assert_error(response, 422, "validation_failed")

    @covers("L10")
    def test_error_envelope_malformed_missing_wrong_and_unknown_fields(self):
        malformed = self.request("POST", "/releases", token="feed-secret", raw=b"{",
                                 headers={"Content-Type": "application/json", "Idempotency-Key": "m"})
        self.assert_error(malformed, 422, "validation_failed")
        bodies = [{}, {"package": "p", "version": "1.0.0"},
                  {"package": "p", "version": "1.0.0", "day": 0, "extra": 1}]
        for body in bodies:
            self.assert_error(self.post("/releases", body, "feed-secret"), 422, "validation_failed")
        self.assert_error(self.post("/advisories", {"advisory_id": "A", "package": "p",
            "ranges": [{"introduced": None, "fixed": None, "extra": 0}],
            "severity": 1, "likelihood": 1, "day": 0}, "feed-secret"), 422, "validation_failed")
        unknown = self.post("/deployments/no-such/scans", {"day": 0, "packages": []}, "scan-secret")
        self.assert_error(unknown, 404, "not_found")

    @covers("L10", "L12", "L21")
    def test_mandated_validation_order(self):
        body = {"day": -1, "extra": True}
        self.assert_error(self.post("/releases", body, None), 401, "unauthenticated")
        self.assert_error(self.post("/releases", body, "t1-secret"), 403, "forbidden")
        self.assert_error(self.post("/deployments/no-such/scans", body, "scan-secret"), 404, "not_found")
        self.release(day=10)
        no_key = self.request("POST", "/releases", token="feed-secret", body={
            "package": "p", "version": "1.0.0", "day": 1})
        self.assert_error(no_key, 422, "validation_failed")
        stale_before_state = self.post("/deployments/d1/scans", {"day": 1, "packages": [
            {"package": "unknown", "version": "1.0.0"}]}, "scan-secret")
        self.assert_error(stale_before_state, 409, "stale_time")

    @covers("L11")
    def test_reset_atomic_schema_and_pristine_state(self):
        self.release(day=12)
        invalid = [
            {"teams": [{"team_id": "t", "token": "t"}, {"team_id": "t", "token": "other"}],
             "deployments": [], "feed_token": "f", "scanner_token": "s", "ops_token": "o"},
            {"teams": [{"team_id": "t", "token": "same"}], "deployments": [],
             "feed_token": "same", "scanner_token": "s", "ops_token": "o"},
            {"teams": [{"team_id": "t", "token": "t"}], "deployments": [
                {"deployment_id": "d", "team_id": "missing", "criticality": 3, "windows": [0]}],
             "feed_token": "f", "scanner_token": "s", "ops_token": "o"},
            {"teams": [{"team_id": "t", "token": "t"}], "deployments": [
                {"deployment_id": "d", "team_id": "t", "criticality": 0, "windows": [0]}],
             "feed_token": "f", "scanner_token": "s", "ops_token": "o"},
            {"teams": [{"team_id": "t", "token": "t"}], "deployments": [
                {"deployment_id": "d", "team_id": "t", "criticality": 3, "windows": [0, 0]}],
             "feed_token": "f", "scanner_token": "s", "ops_token": "o"},
        ]
        for index, body in enumerate(invalid):
            with self.subTest(body=body):
                self.assert_error(self.reset(body, expected=422), 422, "validation_failed")
                self.release(package=f"still-there-{index}", day=12)
        self.reset()
        deployment = self.deployment()
        self.assertIsNone(deployment["last_scan_day"])
        self.assertEqual([], deployment["packages"])
        self.assertEqual([], self.exposures()["exposures"])
        summary = self.assert_status(self.request("GET", "/summary", token="ops-secret"), 200)
        self.assertEqual(0, summary["day"])
        self.release(package="day-zero-works", day=0)

    @covers("L12")
    def test_bearer_roles_and_cross_team_not_found(self):
        for token in (None, "unknown"):
            self.assert_error(self.request("GET", "/summary", token=token), 401, "unauthenticated")
        self.assert_error(self.request("GET", "/summary", token="t1-secret"), 403, "forbidden")
        self.assert_error(self.request("GET", "/deployments/d1", token="t2-secret"), 404, "not_found")
        self.assert_error(self.request("GET", "/exposures?deployment_id=d1", token="t2-secret"), 404, "not_found")
        self.assert_error(self.post("/releases", {"package": "p", "version": "1.0.0", "day": 0},
                                    "scan-secret"), 403, "forbidden")
        self.assert_error(self.post("/plans", {"day": 0, "slots": 0}, "t1-secret"), 403, "forbidden")

    @covers("L13")
    def test_team_token_rotation_history_uniqueness_and_key_scope(self):
        key = self.key("before-rotation")
        body = {"package": "libz", "version": "1.0.0", "day": 0}
        # Rotation keeps a team's idempotency scope; a team cannot publish releases.
        response = self.post("/tokens", {"team_id": "t1", "token": "new-t1", "day": 2},
                             "ops-secret")
        body_out = self.assert_status(response, 200)
        self.assertEqual({"team_id": "t1", "day": 2}, body_out["token"])
        self.assertNotIn("token", body_out["token"])
        self.assert_error(self.request("GET", "/deployments/d1", token="t1-secret"), 401, "unauthenticated")
        self.assert_status(self.request("GET", "/deployments/d1", token="new-t1"), 200)
        self.assert_error(self.post("/tokens", {"team_id": "t2", "token": "t1-secret", "day": 3},
                                    "ops-secret"), 409, "token_taken")
        self.assert_error(self.post("/tokens", {"team_id": "t2", "token": "new-t1", "day": 3},
                                    "ops-secret"), 409, "token_taken")
        self.assert_error(self.post("/tokens", {"team_id": "unknown", "token": "unused", "day": 3},
                                    "ops-secret"), 404, "not_found")

    @covers("L13")
    def test_token_body_alternatives_and_response_shape(self):
        # S1-R1: exactly team_id, role=feed, or role=scanner alternatives.
        invalid = [
            {"role": "team", "team_id": "t1", "token": "bad", "day": 0},
            {"feed": True, "token": "bad", "day": 0},
            {"scanner": True, "token": "bad", "day": 0},
            {"role": "feed", "team_id": "t1", "token": "bad", "day": 0},
            {"role": "scanner", "team_id": "t1", "token": "bad", "day": 0},
            {"team_id": "t1", "role": "feed", "token": "bad", "day": 0},
            {"team_id": "t1", "token": "bad", "day": 0, "extra": None},
        ]
        for body in invalid:
            self.assert_error(self.post("/tokens", body, "ops-secret"), 422, "validation_failed")
        valid = [{"role": "feed", "token": "feed-two", "day": 1},
                 {"role": "scanner", "token": "scanner-two", "day": 2}]
        for body in valid:
            response = self.post("/tokens", body, "ops-secret")
            self.assert_status(response, 200)
            self.assertNotIn("token", response[1]["token"])
        self.assert_error(self.request("POST", "/releases", token="feed-secret"), 401, "unauthenticated")
        self.assert_status(self.post("/releases", {"package": "p", "version": "1.0.0", "day": 3},
                                     "feed-two"), 201)
        old_scanner = self.post("/deployments/d1/scans", {"day": 3, "packages": []}, "scan-secret")
        self.assert_error(old_scanner, 401, "unauthenticated")
        self.assert_status(self.post("/deployments/d1/scans", {"day": 3, "packages": []},
                                     "scanner-two"), 200)

    @covers("L14")
    def test_release_response_duplicate_and_package_creation(self):
        response = self.release(package="libz", version="1.2.0", day=4)
        self.assertEqual({"package": "libz", "version": "1.2.0", "day": 4}, response[1]["release"])
        duplicate = self.post("/releases", {"package": "libz", "version": "1.2.0", "day": 5},
                              "feed-secret")
        self.assert_error(duplicate, 409, "already_released")
        unknown = self.post("/deployments/d1/scans", {"day": 5, "packages": [
            {"package": "other", "version": "1.0.0"}]}, "scan-secret")
        self.assert_error(unknown, 409, "unknown_release")
        self.release(package="other", version="1.0.0", day=5)
        self.scan(day=5, packages=[{"package": "other", "version": "1.0.0"}])

    @covers("L15")
    def test_advisory_response_bounds_duplicate_exploited_and_ops_get(self):
        response = self.advisory(day=3)
        expected = {"advisory_id": "A1", "package": "libz",
                    "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
                    "severity": 75, "likelihood": 120, "published_day": 3, "exploited_day": None}
        self.assertEqual(expected, response[1]["advisory"])
        for severity, likelihood in ((-1, 0), (101, 0), (0, -1), (0, 1001), (1.0, 0)):
            body = {"advisory_id": "bad", "package": "p", "ranges": [{"introduced": None, "fixed": None}],
                    "severity": severity, "likelihood": likelihood, "day": 3}
            self.assert_error(self.post("/advisories", body, "feed-secret"), 422, "validation_failed")
        duplicate = self.post("/advisories", {"advisory_id": "A1", "package": "libz",
            "ranges": [{"introduced": None, "fixed": None}], "severity": 75,
            "likelihood": 120, "day": 4}, "feed-secret")
        self.assert_error(duplicate, 409, "already_exists")
        flagged = self.post("/advisories/A1/exploited", {"day": 9}, "feed-secret")
        self.assertEqual(9, self.assert_status(flagged, 200)["advisory"]["exploited_day"])
        again = self.post("/advisories/A1/exploited", {"day": 10}, "feed-secret")
        self.assert_error(again, 409, "already_exploited")
        fetched = self.assert_status(self.request("GET", "/advisories/A1", token="ops-secret"), 200)
        self.assertEqual(9, fetched["advisory"]["exploited_day"])
        self.assert_error(self.request("GET", "/advisories/A1", token="t1-secret"), 403, "forbidden")


if __name__ == "__main__":
    unittest.main()
