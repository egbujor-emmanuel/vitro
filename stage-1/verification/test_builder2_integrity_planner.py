import copy
import hashlib
import json

from common import APITest, covers


class IntegrityAndPlannerTests(APITest):
    @covers("L22", "L24")
    def test_export_mac_rejects_tampering_missing_and_wrong_mac_atomically(self):
        self.release()
        exported = self.assert_status(self.request("GET", "/_test/export"), 200)
        self.assertIn("exportMac", exported)
        self.assertNotIn("exportHash", exported)
        self.assertEqual(64, len(exported["exportMac"]))

        tampered = copy.deepcopy(exported)
        tampered["highest_day"] = 99
        tampered["exportHash"] = hashlib.sha256(
            json.dumps(tampered, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        response = self.request("POST", "/_test/import", body=tampered, timeout=10.0)
        self.assert_error(response, 422, "validation_failed")
        self.assertEqual(exported, self.assert_status(self.request("GET", "/_test/export"), 200))

        missing = copy.deepcopy(exported)
        del missing["exportMac"]
        response = self.request("POST", "/_test/import", body=missing, timeout=10.0)
        self.assert_error(response, 422, "validation_failed")

        wrong = copy.deepcopy(exported)
        wrong["exportMac"] = "0" * 64
        response = self.request("POST", "/_test/import", body=wrong, timeout=10.0)
        self.assert_error(response, 422, "validation_failed")
        self.assertEqual(exported, self.assert_status(self.request("GET", "/_test/export"), 200))

    @covers("L22")
    def test_export_mac_survives_reset_and_restart(self):
        self.release()
        exported = self.assert_status(self.request("GET", "/_test/export"), 200)
        self.reset()
        self.restart(abrupt=True)
        response = self.request("POST", "/_test/import", body=exported, timeout=10.0)
        self.assertEqual(204, response[0], response[1])
        exported_again = self.assert_status(self.request("GET", "/_test/export"), 200)
        self.assertEqual(exported["exportMac"], exported_again["exportMac"])

    @covers("L24")
    def test_planner_chooses_release_closing_total_exposure_weight(self):
        self.release("libz", "1.0.0", day=0)
        self.release("libz", "1.5.0", day=0)
        self.release("libz", "2.0.0", day=0)
        self.advisory(
            "A1", ranges=[{"introduced": "1.0.0", "fixed": "1.5.0"}],
            severity=90, day=0,
        )
        self.advisory(
            "A2", ranges=[{"introduced": "1.0.0", "fixed": "2.0.0"}],
            severity=80, day=0,
        )
        self.scan(day=1, packages=[{"package": "libz", "version": "1.0.0"}])
        plan = self.assert_status(self.plan(day=7, slots=1), 201)["plan"]
        self.assertEqual(
            [{"deployment_id": "d1", "package": "libz", "version": "2.0.0"}],
            plan["upgrades"],
        )
