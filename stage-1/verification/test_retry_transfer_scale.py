import copy
import hashlib
import json
import unittest

from common import APITest, covers


class RetryTransferAndScaleTests(APITest):
    @covers("L21")
    def test_idempotency_key_required_length_and_charset_independent_scope(self):
        for key in (None, "", "x" * 201):
            response = self.request("POST", "/releases", token="feed-secret", body={
                "package": "libz", "version": "1.0.0", "day": 0}, key=key)
            self.assert_error(response, 422, "validation_failed")
        self.release(key="x" * 200)

    @covers("L21")
    def test_replay_success_refusal_reuse_body_and_path(self):
        body = {"package": "libz", "version": "1.0.0", "day": 0}
        key = self.key("success")
        first = self.post("/releases", body, "feed-secret", key=key)
        self.assert_status(first, 201)
        replay = self.post("/releases", body, "feed-secret", key=key)
        self.assertEqual((first[0], first[1]), (replay[0], replay[1]))
        changed = dict(body, version="1.0.1")
        self.assert_error(self.post("/releases", changed, "feed-secret", key=key),
                          409, "idempotency_key_reuse")
        refusal_key = self.key("refusal")
        refusal_body = {"package": "libz", "version": "1.0.0", "day": 1}
        refusal = self.post("/releases", refusal_body, "feed-secret", key=refusal_key)
        self.assert_error(refusal, 409, "already_released")
        refusal_replay = self.post("/releases", refusal_body, "feed-secret", key=refusal_key)
        self.assertEqual((refusal[0], refusal[1]), (refusal_replay[0], refusal_replay[1]))
        self.advisory("A1", day=1)
        cross_path = self.post("/advisories/A1/exploited", {"day": 1}, "feed-secret", key=key)
        self.assert_error(cross_path, 409, "idempotency_key_reuse")

    @covers("L13", "L21")
    def test_idempotency_scope_is_caller_not_token(self):
        key = self.key("team-key")
        body = {"day": 1, "criticality": 4}
        # Ops rotation is not exposed by §5; use a team-scoped endpoint through reset import
        # only for team tokens. A team key is rejected by role before key processing, so the
        # observable caller-scope requirement is tested with feed rotation.
        first = self.post("/releases", {"package": "libz", "version": "1.0.0", "day": 0},
                          "feed-secret", key=key)
        self.assert_status(first, 201)
        self.post("/tokens", {"role": "feed", "token": "feed-new", "day": 1},
                  "ops-secret", expected=200)
        replay = self.post("/releases", {"package": "libz", "version": "1.0.0", "day": 0},
                           "feed-new", key=key)
        self.assertEqual((first[0], first[1]), (replay[0], replay[1]))

    @covers("L21")
    def test_every_required_endpoint_replays_and_callers_do_not_share_keys(self):
        self.release("libz", "1.2.0", 0)
        operations = [
            ("/advisories", {"advisory_id": "A1", "package": "libz",
             "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
             "severity": 75, "likelihood": 100, "day": 0}, "feed-secret"),
            ("/advisories/A1/exploited", {"day": 1}, "feed-secret"),
            ("/deployments/d1/scans", {"day": 2, "packages": [
                {"package": "libz", "version": "1.2.0"}]}, "scan-secret"),
            ("/deployments/d1/changes", {"day": 3, "criticality": 4}, "ops-secret"),
            ("/tokens", {"team_id": "t1", "token": "t1-next", "day": 4}, "ops-secret"),
            ("/plans", {"day": 7, "slots": 0}, "ops-secret"),
        ]
        for path, body, token in operations:
            with self.subTest(path=path):
                missing = self.request("POST", path, token=token, body=body)
                self.assert_error(missing, 422, "validation_failed")
                key = self.key("replay")
                first = self.post(path, body, token, key=key)
                self.assertIn(first[0], (200, 201), first[1])
                replay = self.post(path, body, token, key=key)
                self.assertEqual((first[0], first[1]), (replay[0], replay[1]))
        shared_key = self.key("shared-across-callers")
        self.post("/releases", {"package": "shared", "version": "1.0.0", "day": 8},
                  "feed-secret", key=shared_key, expected=201)
        self.post("/deployments/d2/scans", {"day": 8, "packages": []},
                  "scan-secret", key=shared_key, expected=200)
        self.post("/plans", {"day": 9, "slots": 0}, "ops-secret",
                  key=shared_key, expected=201)

    @covers("L7", "L21")
    def test_abrupt_restart_preserves_state_and_completed_replays(self):
        body = {"package": "libz", "version": "1.0.0", "day": 5}
        key = self.key("durable")
        first = self.post("/releases", body, "feed-secret", key=key)
        self.assert_status(first, 201)
        self.release("other", "1.0.0", day=5)
        self.scan(day=6, packages=[{"package": "other", "version": "1.0.0"}])
        self.restart(abrupt=True)
        replay = self.post("/releases", body, "feed-secret", key=key)
        self.assertEqual((first[0], first[1]), (replay[0], replay[1]))
        self.assertEqual(6, self.deployment()["last_scan_day"])
        stale = self.post("/releases", {"package": "late", "version": "1.0.0", "day": 4},
                          "feed-secret")
        self.assert_error(stale, 409, "stale_time")

    @covers("L7", "L21")
    def test_immediate_kill_after_every_acknowledgement_is_durable(self):
        for trial in range(20):
            body = {"package": f"durable-{trial}", "version": "1.0.0", "day": trial}
            key = self.key(f"immediate-{trial}")
            first = self.post("/releases", body, "feed-secret", key=key)
            self.assert_status(first, 201)
            self.restart(abrupt=True)
            replay = self.post("/releases", body, "feed-secret", key=key)
            self.assertEqual((first[0], first[1]), (replay[0], replay[1]))
            duplicate = self.post("/releases", body, "feed-secret")
            self.assert_error(duplicate, 409, "already_released")

    @covers("L21", "L23")
    def test_fifty_concurrent_identical_replays_are_all_or_nothing(self):
        body = {"package": "libz", "version": "1.0.0", "day": 0}
        key = self.key("concurrent")
        responses = self.concurrent([
            lambda: self.request("POST", "/releases", token="feed-secret", body=body, key=key)
            for _ in range(50)])
        for response in responses:
            self.assert_status(response, 201)
            self.assertLessEqual(response[2], 1.0)
        duplicate = self.post("/releases", body, "feed-secret")
        self.assert_error(duplicate, 409, "already_released")

    @covers("L22")
    def test_export_import_complete_round_trip(self):
        release_body = {"package": "libz", "version": "1.0.0", "day": 0}
        release_key = self.key("roundtrip")
        first = self.post("/releases", release_body, "feed-secret", key=release_key)
        self.release("libz", "1.2.0", 0)
        self.advisory(day=0)
        self.scan(day=1)
        self.post("/advisories/A1/exploited", {"day": 2}, "feed-secret", expected=200)
        self.post("/deployments/d1/changes", {"day": 3, "criticality": 5},
                  "ops-secret", expected=200)
        self.scan(day=4, packages=[{"package": "libz", "version": "1.2.0"}])
        self.scan(day=5, packages=[{"package": "libz", "version": "1.0.0"}])
        refusal_body = {"package": "libz", "version": "1.0.0", "day": 6}
        refusal_key = self.key("cached-refusal")
        refusal = self.post("/releases", refusal_body, "feed-secret", key=refusal_key)
        self.assert_error(refusal, 409, "already_released")
        plan_key = self.key("plan")
        plan_body = {"day": 7, "slots": 1}
        first_plan = self.post("/plans", plan_body, "ops-secret", key=plan_key)
        self.assert_status(first_plan, 201)
        self.post("/tokens", {"team_id": "t1", "token": "rotated-t1", "day": 8},
                  "ops-secret", expected=200)
        exported = self.assert_status(self.request("GET", "/_test/export"), 200)
        self.assertIsInstance(exported, dict)
        self.restart(abrupt=True)
        self.reset()
        imported = self.request("POST", "/_test/import", body=exported, timeout=10.0)
        self.assertEqual(204, imported[0], imported[1])
        self.assertLessEqual(imported[2], 10.0)
        exported_again = self.assert_status(self.request("GET", "/_test/export"), 200)
        self.assertEqual(exported, exported_again)
        for body, key, original in ((release_body, release_key, first),
                                    (refusal_body, refusal_key, refusal)):
            replay = self.post("/releases", body, "feed-secret", key=key)
            self.assertEqual((original[0], original[1]), (replay[0], replay[1]))
        replay_plan = self.post("/plans", plan_body, "ops-secret", key=plan_key)
        self.assertEqual((first_plan[0], first_plan[1]), (replay_plan[0], replay_plan[1]))
        stale = self.post("/releases", {"package": "late", "version": "1.0.0", "day": 7},
                          "feed-secret")
        self.assert_error(stale, 409, "stale_time")
        exposure = self.exposures()["exposures"][0]
        self.assertEqual(5, exposure["opened_day"])
        self.assertTrue(exposure["exploited"])
        restored = self.deployment()
        self.assertEqual(5, restored["criticality"])
        self.assertEqual(5, restored["last_scan_day"])
        self.assert_status(self.request("GET", "/deployments/d1", token="rotated-t1"), 200)
        self.assert_error(self.request("GET", "/deployments/d1", token="t1-secret"), 401, "unauthenticated")

    @covers("L22")
    def test_foreign_or_modified_import_is_atomic_422(self):
        self.release(day=0)
        self.advisory(day=0, severity=50)
        self.scan(day=1)
        self.post("/deployments/d1/changes", {"day": 2, "criticality": 5},
                  "ops-secret", expected=200)
        self.plan(day=3, slots=1)
        exported = self.assert_status(self.request("GET", "/_test/export"), 200)
        self.assertEqual(204, self.request("POST", "/_test/import", body=exported,
                                           timeout=10.0)[0])
        foreign = [None, {}, [], {"teams": []}, "not a service document"]
        modified = copy.deepcopy(exported)
        modified["not_produced_by_service"] = True
        foreign.append(modified)
        for document in foreign:
            with self.subTest(document=document):
                response = self.request("POST", "/_test/import", body=document, timeout=10.0)
                self.assert_error(response, 422, "validation_failed")
                self.assertEqual(exported, self.assert_status(self.request("GET", "/_test/export"), 200))

        mutations = []
        for key in exported:
            document = copy.deepcopy(exported)
            del document[key]
            mutations.append((f"remove top-level {key}", document))

        def collect_mutations(value, path=()):
            if isinstance(value, dict):
                for key, child in value.items():
                    collect_mutations(child, path + (key,))
                return
            if isinstance(value, list):
                if value:
                    document = copy.deepcopy(exported)
                    target = document
                    for part in path[:-1]:
                        target = target[part]
                    target[path[-1]] = []
                    mutations.append((f"clear {path}", document))
                for index, child in enumerate(value):
                    collect_mutations(child, path + (index,))
                return
            if isinstance(value, bool):
                replacement = not value
            elif isinstance(value, int):
                replacement = value + 1
            elif isinstance(value, float):
                replacement = value + 0.5
            elif value is None:
                replacement = "tampered"
            else:
                replacement = str(value) + "-tampered"
            document = copy.deepcopy(exported)
            target = document
            for part in path[:-1]:
                target = target[part]
            target[path[-1]] = replacement
            mutations.append((f"change {path}", document))

        collect_mutations(exported)
        self.assertGreater(len(mutations), 20)
        for label, document in mutations:
            with self.subTest(mutation=label):
                response = self.request("POST", "/_test/import", body=document, timeout=10.0)
                self.assert_error(response, 422, "validation_failed")
                self.assertEqual(exported, self.assert_status(self.request("GET", "/_test/export"), 200))
        if "exportHash" in exported:
            forged = copy.deepcopy(exported)
            forged["highest_day"] += 1

            def canonical(value):
                if isinstance(value, dict):
                    return {key: canonical(child) for key, child in value.items()
                            if key not in ("exposureIndex", "exportHash")}
                if isinstance(value, list):
                    return [canonical(child) for child in value]
                return value

            encoded = json.dumps(canonical(forged), sort_keys=True,
                                 separators=(",", ":"), ensure_ascii=False).encode()
            forged["exportHash"] = hashlib.sha256(encoded).hexdigest()
            response = self.request("POST", "/_test/import", body=forged, timeout=10.0)
            self.assert_error(response, 422, "validation_failed")
            self.assertEqual(exported, self.assert_status(self.request("GET", "/_test/export"), 200))
        malformed = self.request("POST", "/_test/import", raw=b"{", headers={"Content-Type": "application/json"},
                                 timeout=10.0)
        self.assert_error(malformed, 422, "validation_failed")

    @covers("L23")
    def test_maximum_documented_volume_and_request_deadlines(self):
        teams = [{"team_id": f"t{i:02}", "token": f"team-{i}"} for i in range(20)]
        deployments = [{"deployment_id": f"d{i:03}", "team_id": f"t{i % 20:02}",
                        "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6]} for i in range(300)]
        self.reset({"teams": teams, "deployments": deployments, "feed_token": "feed-secret",
                    "scanner_token": "scan-secret", "ops_token": "ops-secret"})

        def release_job(index):
            package = f"p{index % 100:02}"
            version = f"{index // 100 + 1}.0.0"
            return self.request("POST", "/releases", token="feed-secret", body={
                "package": package, "version": version, "day": 0}, key=f"volume-r-{index}")
        responses = self.concurrent([lambda i=i: release_job(i) for i in range(3000)])
        for response in responses:
            self.assert_status(response, 201)
            self.assertLessEqual(response[2], 1.0)

        def advisory_job(index):
            return self.request("POST", "/advisories", token="feed-secret", body={
                "advisory_id": f"A{index:03}", "package": f"p{index % 100:02}",
                "ranges": [{"introduced": "0.0.0", "fixed": None}], "severity": 50,
                "likelihood": 100, "day": 0}, key=f"volume-a-{index}")
        responses = self.concurrent([lambda i=i: advisory_job(i) for i in range(600)])
        for response in responses:
            self.assert_status(response, 201)
            self.assertLessEqual(response[2], 1.0)

        packages = [{"package": f"p{i:02}", "version": "1.0.0"} for i in range(30)]
        def scan_job(index):
            return self.request("POST", f"/deployments/d{index:03}/scans", token="scan-secret",
                                body={"day": 1, "packages": packages}, key=f"volume-s-{index}")
        responses = self.concurrent([lambda i=i: scan_job(i) for i in range(300)])
        for response in responses:
            self.assert_status(response, 200)
            self.assertLessEqual(response[2], 1.0)
        for day in range(2, 180):
            response = self.post("/plans", {"day": day, "slots": 0}, "ops-secret")
            self.assert_status(response, 201)
            self.assertLessEqual(response[2], 1.0)
        summary_response = self.request("GET", "/summary", token="ops-secret")
        summary = self.assert_status(summary_response, 200)
        self.assertLessEqual(summary_response[2], 1.0)
        self.assertEqual(179, summary["day"])
        self.assertEqual(54000, summary["open_exposures"])
        self.assertEqual(54000 * 3 * 50 * 5, summary["risk"])
        self.assertEqual(30, len(self.deployment("d299")["packages"]))


if __name__ == "__main__":
    unittest.main()
