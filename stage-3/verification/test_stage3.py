import copy
import json
import os
import pathlib
import socket
import subprocess
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE = os.environ.get("EXPOSURE_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
TOKENS = {r: os.environ.get("EXPOSURE_" + r.upper() + "_TOKEN", r) for r in ("feed", "scanner", "ops", "team")}


def call(method, path, role=None, body=None, key=None, token=None, base=None):
    if method == "POST" and key is None and (role or token) and path != "/_test/import":
        key = "auto-" + uuid.uuid4().hex
    headers = {"Accept": "application/json"}
    if role or token:
        headers["Authorization"] = "Bearer " + (token or TOKENS[role])
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":")).encode()
        headers["Content-Type"] = "application/json"
    if key:
        headers["Idempotency-Key"] = key
    request = urllib.request.Request((base or BASE) + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status, response_headers, raw = response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        status, response_headers, raw = error.code, dict(error.headers), error.read()
    try:
        payload = json.loads(raw) if raw else None
    except (ValueError, UnicodeDecodeError):
        payload = raw.decode("utf-8", "replace")
    return status, response_headers, payload


def error_code(payload):
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        return payload["error"].get("code")
    return payload.get("error") if isinstance(payload, dict) else payload


class Stage3(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.ns = uuid.uuid4().hex[:12]
        self.deployments = []
        self.plan_day = 0
        self.expect(call("POST", "/_test/reset", body={
            "teams": [{"team_id": "t1", "token": TOKENS["team"]}],
            "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 2, "windows": list(range(7))}],
            "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"], "ops_token": TOKENS["ops"]}), 204)

    def name(self, prefix="p"):
        return f"{prefix}-{self.ns}-{uuid.uuid4().hex[:6]}"

    def expect(self, result, status):
        self.assertEqual(status, result[0], result[2])
        return result[2]

    def invalid(self, result):
        self.assertEqual(422, result[0], result[2])
        self.assertEqual("validation_failed", error_code(result[2]), result[2])

    def release(self, package, version, day=0, ecosystem="plain", requires=None):
        body = {"package": package, "version": version, "day": day}
        if ecosystem != "plain":
            body["ecosystem"] = ecosystem
        if requires is not None:
            body["requires"] = requires
        return self.expect(call("POST", "/releases", "feed", body, self.name("k")), 201)["release"]

    def scan(self, deployment, packages, day=0):
        return self.expect(call("POST", f"/deployments/{deployment}/scans", "scanner",
                                {"day": day, "packages": packages}, self.name("k")), 200)["deployment"]

    def advisory(self, package, introduced, fixed, day=1, ecosystem="plain", severity=50, advisory_id=None):
        body = {"advisory_id": advisory_id or self.name("a"), "package": package, "day": day,
                "ranges": [{"introduced": introduced, "fixed": fixed}], "severity": severity, "likelihood": 100}
        if ecosystem != "plain":
            body["ecosystem"] = ecosystem
        return self.expect(call("POST", "/advisories", "feed", body, self.name("k")), 201)["advisory"]

    def plan(self, day=None, slots=10):
        if day is None:
            self.plan_day += 1
            day = self.plan_day
        payload = self.expect(call("POST", "/plans", "ops", {"day": day, "slots": slots}, self.name("k")), 201)
        return payload["plan"]["upgrades"]

    def exposures(self, query=""):
        payload = self.expect(call("GET", "/exposures" + query, "ops"), 200)
        return payload["exposures"]

    def upgrade_set(self, upgrades, deployment):
        return {(item["ecosystem"], item["package"], item["version"]) for item in upgrades
                if item["deployment_id"] == deployment}

    def start_stage2(self):
        repo = pathlib.Path(__file__).resolve().parents[2]
        data_dir = repo / ".scratch" / "verifier" / ("stage2-" + uuid.uuid4().hex[:12])
        data_dir.mkdir(parents=True, exist_ok=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        process = subprocess.Popen(["node", str(repo / "stage-2" / "server.js")],
                                   env=dict(os.environ, PORT=str(port), DATA_DIR=str(data_dir)),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(base + "/health", timeout=1) as response:
                    if response.status == 200:
                        return process, base
            except (OSError, urllib.error.URLError):
                time.sleep(0.05)
        process.terminate()
        process.wait(timeout=5)
        self.fail("stage-2 service did not become healthy")

    def start_stage3(self, data_dir=None, port=None):
        repo = pathlib.Path(__file__).resolve().parents[2]
        if data_dir is None:
            data_dir = repo / ".scratch" / "verifier" / ("stage3-" + uuid.uuid4().hex[:12])
        data_dir.mkdir(parents=True, exist_ok=True)
        if port is None:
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
                        return process, base, data_dir, port
            except (OSError, urllib.error.URLError):
                time.sleep(0.05)
        process.terminate()
        process.wait(timeout=5)
        self.fail("stage-3 service did not become healthy")

    def reset_stage2(self, base):
        self.expect(call("POST", "/_test/reset", body={
            "teams": [{"team_id": "t1", "token": TOKENS["team"]}],
            "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 2,
                             "windows": list(range(7))}],
            "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"],
            "ops_token": TOKENS["ops"]}, base=base), 204)

    def import_then_add_same_package_advisory(self, target_base):
        process, stage2_base = self.start_stage2()
        try:
            self.reset_stage2(stage2_base)
            self.expect(call("POST", "/releases", "feed", {"ecosystem": "heron", "package": "lib",
                "version": "1.0", "day": 0}, self.name("k"), base=stage2_base), 201)
            first = self.name("imported-a1")
            second = self.name("later-a2")
            for advisory_id, day in ((first, 1),):
                self.expect(call("POST", "/advisories", "feed", {"advisory_id": advisory_id,
                    "ecosystem": "heron", "package": "lib", "day": day,
                    "ranges": [{"introduced": "1.0", "fixed": "2.0"}], "severity": 50,
                    "likelihood": 100}, self.name("k"), base=stage2_base), 201)
            self.expect(call("POST", "/deployments/d1/scans", "scanner", {"day": 4,
                "packages": [{"ecosystem": "heron", "package": "lib", "version": "1.0"}]},
                self.name("k"), base=stage2_base), 200)
            document = self.expect(call("GET", "/_test/export", base=stage2_base), 200)
            self.assertEqual(204, call("POST", "/_test/import", body=document, base=target_base)[0])
            self.expect(call("POST", "/deployments/d1/scans", "scanner", {"day": 6,
                "packages": [{"ecosystem": "heron", "package": "lib", "version": "1.0"}]},
                self.name("k"), base=target_base), 200)
            self.expect(call("POST", "/advisories", "feed", {"advisory_id": second,
                "ecosystem": "heron", "package": "lib", "day": 7,
                "ranges": [{"introduced": "1.0", "fixed": "2.0"}], "severity": 50,
                "likelihood": 100}, self.name("k"), base=target_base), 201)
            return first, second
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l2_release_requires_validation_limits_and_distinctness(self):
        package = self.name()
        no_requirements = self.release(package, "1.0.0")
        self.assertEqual([], no_requirements["requires"])
        required = self.release(self.name(), "2.0.0", requires=[{"package": package, "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}])
        self.assertEqual(1, len(required["requires"]))
        self.assertEqual(package, required["requires"][0]["package"])
        self.assertEqual({"introduced": "1.0.0", "fixed": "2.0.0"}, required["requires"][0]["range"])
        valid_range = {"introduced": None, "fixed": None}
        requirements = [{"package": self.name("q"), "range": valid_range} for _ in range(10)]
        self.release(self.name(), "3.0.0", requires=requirements)
        invalid_requirements = [
            [{"package": package, "range": valid_range} for _ in range(11)],
            [{"package": package, "range": valid_range}, {"package": package, "range": valid_range}],
            [{"package": package, "range": {"introduced": "2.0.0", "fixed": "1.0.0"}}],
            [{"package": package, "range": {"introduced": "bad", "fixed": None}}],
            [{"package": package, "range": {"introduced": None, "fixed": "bad"}}],
            [{"package": package, "range": {"introduced": None}}],
            [{"package": package, "extra": "x"}],
            [{"package": "bad name", "range": valid_range}],
        ]
        for requires in invalid_requirements:
            with self.subTest(requires=requires):
                self.invalid(call("POST", "/releases", "feed", {"package": self.name(), "version": "1.0.0",
                                                               "day": 0, "requires": requires}, self.name("k")))

    def test_l2_requirement_package_is_distinct_and_same_ecosystem(self):
        package = self.name()
        self.release(package, "1.0.0")
        self.invalid(call("POST", "/releases", "feed", {"package": package, "version": "2.0.0", "day": 0,
            "requires": [{"package": package, "range": {"introduced": None, "fixed": None}}]}, self.name("k")))

    def test_l2_more_than_ten_distinct_requirements_rejected(self):
        requirements = [{"package": self.name("required"), "range": {"introduced": None, "fixed": None}}
                        for _ in range(11)]
        self.invalid(call("POST", "/releases", "feed", {"package": self.name(), "version": "1.0.0",
                                                           "day": 0, "requires": requirements}, self.name("k")))

    def test_l2_requirement_range_uses_release_ecosystem_order(self):
        client = self.name("client")
        library = self.name("lib")
        self.release(library, "1.0.0", ecosystem="heron")
        self.release(client, "1.0", ecosystem="heron", requires=[{"package": library,
            "range": {"introduced": "1.0", "fixed": "2.0"}}])
        self.invalid(call("POST", "/releases", "feed", {"ecosystem": "heron", "package": self.name(),
            "version": "1.0", "day": 0, "requires": [{"package": library, "range": {"introduced": "2.0", "fixed": "1.0"}}]}, self.name("k")))

    def test_l2_requirement_holds_when_running_version_is_in_range(self):
        client = self.name("client")
        library = self.name("lib")
        self.release(library, "1.0.0")
        self.release(library, "2.0.0")
        self.release(client, "1.0.0", requires=[{"package": library, "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}])
        self.scan("d1", [{"package": client, "version": "1.0.0"}, {"package": library, "version": "1.0.0"}], 1)
        self.assertEqual(2, len(self.scan("d1", [{"package": client, "version": "1.0.0"},
                                                 {"package": library, "version": "2.0.0"}], 2)["packages"]))

    def test_l2_unreleased_required_package_is_allowed(self):
        client = self.name("client")
        future = self.name("future")
        self.release(client, "1.0.0", requires=[{"package": future,
            "range": {"introduced": "1.0.0", "fixed": None}}])
        self.release(client, "2.0.0", requires=[{"package": future,
            "range": {"introduced": "1.0.0", "fixed": None}}])

    def test_l3_top_level_via_reachability_order_and_cycles(self):
        api = "api"
        worker = "worker"
        lib = "lib"
        for package in (api, worker, lib):
            self.release(package, "1.0.0")
        self.release(api, "2.0.0", requires=[{"package": lib, "range": {"introduced": None, "fixed": None}}])
        self.release(worker, "2.0.0", requires=[{"package": api, "range": {"introduced": None, "fixed": None}}])
        self.scan("d1", [{"package": api, "version": "2.0.0"}, {"package": worker, "version": "2.0.0"},
                         {"package": lib, "version": "1.0.0"}], 1)
        advisory_id = self.name("a")
        self.advisory(lib, "1.0.0", "2.0.0", advisory_id=advisory_id)
        rows = [row for row in self.exposures() if row["deployment_id"] == "d1" and row["advisory_id"] == advisory_id]
        self.assertEqual(1, len(rows))
        self.assertEqual(["worker"], rows[0]["via"])

    def test_l3_via_contains_exposed_package_when_top_level(self):
        package = self.name()
        self.release(package, "1.0.0")
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 1)
        advisory_id = self.name("a")
        self.advisory(package, "1.0.0", "2.0.0", advisory_id=advisory_id)
        row = next(row for row in self.exposures() if row["advisory_id"] == advisory_id)
        self.assertEqual([package], row["via"])

    def test_l3_via_lists_multiple_top_level_packages_in_package_order(self):
        library = self.name("library")
        alpha = f"alpha-{self.ns}"
        beta = f"beta-{self.ns}"
        self.release(library, "1.0.0")
        for package in (alpha, beta):
            self.release(package, "2.0.0", requires=[{"package": library,
                "range": {"introduced": None, "fixed": None}}])
        self.scan("d1", [{"package": beta, "version": "2.0.0"},
                         {"package": alpha, "version": "2.0.0"},
                         {"package": library, "version": "1.0.0"}], 1)
        advisory_id = self.name("a")
        self.advisory(library, "1.0.0", "2.0.0", advisory_id=advisory_id)
        row = next(row for row in self.exposures() if row["advisory_id"] == advisory_id)
        self.assertEqual([alpha, beta], row["via"])

    def test_l4_plan_requires_all_requirements_to_hold_after_combined_upgrades(self):
        api = self.name("api")
        worker = self.name("worker")
        lib = self.name("lib")
        self.release(lib, "1.0.0")
        self.release(api, "1.0.0", requires=[{"package": lib, "range": {"introduced": None, "fixed": "1.1.0"}}])
        self.release(worker, "1.0.0", requires=[{"package": lib, "range": {"introduced": None, "fixed": "1.1.0"}}])
        self.release(api, "2.0.0", requires=[{"package": lib, "range": {"introduced": "1.1.0", "fixed": "2.0.0"}}])
        self.release(worker, "2.0.0", requires=[{"package": lib, "range": {"introduced": "1.1.0", "fixed": "2.0.0"}}])
        self.release(lib, "1.1.0")
        self.release(lib, "2.0.0")
        self.scan("d1", [{"package": api, "version": "1.0.0"}, {"package": worker, "version": "1.0.0"},
                         {"package": lib, "version": "1.0.0"}], 1)
        advisory_id = self.name("a")
        self.advisory(lib, "1.0.0", "1.1.0", advisory_id=advisory_id)
        upgrades = self.plan(day=2, slots=3)
        self.assertEqual({(api, "2.0.0"), (worker, "2.0.0"), (lib, "1.1.0")},
                         {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"})

    def test_l4_later_bundle_must_hold_with_earlier_plan_upgrade(self):
        client = self.name("client")
        library = self.name("library")
        self.release(library, "1.0.0")
        self.release(library, "2.0.0")
        self.release(client, "1.0.0")
        self.release(client, "2.0.0", requires=[{"package": library,
            "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}])
        self.scan("d1", [{"package": client, "version": "1.0.0"},
                         {"package": library, "version": "1.0.0"}], 0)
        self.advisory(client, "1.0.0", "2.0.0", day=0, advisory_id=f"a1-{self.ns}")
        self.advisory(library, "1.0.0", "2.0.0", day=0, advisory_id=f"a2-{self.ns}")
        upgrades = self.plan(day=1, slots=10)
        self.assertEqual({(client, "2.0.0")},
                         {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"})

    def test_l4_earlier_bundle_must_hold_with_later_plan_upgrade(self):
        client = self.name("client")
        library = self.name("library")
        self.release(library, "1.0.0")
        self.release(library, "2.0.0")
        self.release(client, "1.0.0")
        self.release(client, "2.0.0", requires=[{"package": library,
            "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}])
        self.scan("d1", [{"package": client, "version": "1.0.0"},
                         {"package": library, "version": "1.0.0"}], 0)
        self.advisory(library, "1.0.0", "2.0.0", day=0, advisory_id=f"a1-{self.ns}")
        self.advisory(client, "1.0.0", "2.0.0", day=0, advisory_id=f"a2-{self.ns}")
        upgrades = self.plan(day=1, slots=10)
        self.assertEqual({(library, "2.0.0")},
                         {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"})

    def test_l4_same_package_upgrades_are_isolated_by_deployment(self):
        package = self.name("package")
        client = self.name("client")
        self.expect(call("POST", "/_test/reset", body={
            "teams": [{"team_id": "t1", "token": TOKENS["team"]}],
            "deployments": [
                {"deployment_id": "d1", "team_id": "t1", "criticality": 2, "windows": list(range(7))},
                {"deployment_id": "d2", "team_id": "t1", "criticality": 2, "windows": list(range(7))}],
            "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"], "ops_token": TOKENS["ops"]}), 204)
        for version in ("1.0.0", "1.2.0", "1.5.0", "2.0.0"):
            self.release(package, version)
        self.release(client, "1.0.0")
        self.release(client, "2.0.0", requires=[{"package": package,
            "range": {"introduced": "1.5.0", "fixed": "2.0.0"}}])
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 0)
        self.scan("d2", [{"package": package, "version": "1.5.0"},
                         {"package": client, "version": "1.0.0"}], 0)
        self.advisory(package, "1.0.0", "1.2.0", day=0, advisory_id=f"ax-{self.ns}")
        self.advisory(client, "1.0.0", "2.0.0", day=0, advisory_id=f"az-{self.ns}")
        upgrades = self.plan(day=1, slots=10)
        self.assertEqual({("d1", package, "1.2.0"), ("d2", client, "2.0.0")},
                         {(item["deployment_id"], item["package"], item["version"]) for item in upgrades})

    def test_l4_upgraded_packages_own_requirements_still_hold(self):
        library = self.name("library")
        client = self.name("client")
        self.release(library, "1.0.0")
        self.release(library, "2.0.0")
        requirement = [{"package": library, "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}]
        self.release(client, "1.0.0", requires=requirement)
        self.release(client, "2.0.0", requires=requirement)
        self.scan("d1", [{"package": client, "version": "1.0.0"},
                         {"package": library, "version": "1.0.0"}], 0)
        self.advisory(library, "1.0.0", "2.0.0", day=0)
        upgrades = self.plan(day=1, slots=10)
        self.assertEqual([], [item for item in upgrades if item["deployment_id"] == "d1"])

    def test_l4_own_requirement_against_stationary_dependency_holds(self):
        client = self.name("client")
        library = self.name("library")
        self.release(client, "1.0.0")
        self.release(client, "2.0.0", requires=[{"package": library,
            "range": {"introduced": "2.0.0", "fixed": None}}])
        self.release(client, "3.0.0")
        self.release(library, "1.0.0")
        self.release(library, "2.0.0")
        self.scan("d1", [{"package": client, "version": "1.0.0"},
                         {"package": library, "version": "1.0.0"}], 0)
        self.advisory(client, "1.0.0", "2.0.0", day=0)
        upgrades = self.plan(day=1, slots=10)
        selected = {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"}
        self.assertIn(selected, [{(client, "3.0.0")}, {(client, "2.0.0"), (library, "2.0.0")}])

    def test_l4_same_vulnerable_package_is_upgraded_on_every_deployment(self):
        package = self.name("package")
        self.expect(call("POST", "/_test/reset", body={
            "teams": [{"team_id": "t1", "token": TOKENS["team"]}],
            "deployments": [
                {"deployment_id": "d1", "team_id": "t1", "criticality": 2, "windows": list(range(7))},
                {"deployment_id": "d2", "team_id": "t1", "criticality": 2, "windows": list(range(7))}],
            "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"], "ops_token": TOKENS["ops"]}), 204)
        self.release(package, "1.0.0")
        self.release(package, "2.0.0")
        for deployment in ("d1", "d2"):
            self.scan(deployment, [{"package": package, "version": "1.0.0"}], 0)
        self.advisory(package, "1.0.0", "2.0.0", day=0)
        upgrades = self.plan(day=1, slots=10)
        self.assertEqual({("d1", package, "2.0.0"), ("d2", package, "2.0.0")},
                         {(item["deployment_id"], item["package"], item["version"]) for item in upgrades})

    def test_l4_upgrade_incompatible_with_other_running_requirement_is_not_selected(self):
        api = self.name("api")
        lib = self.name("lib")
        self.release(api, "1.0.0")
        self.release(lib, "1.0.0")
        self.release(api, "2.0.0", requires=[{"package": lib, "range": {"introduced": "2.0.1", "fixed": None}}])
        self.release(lib, "2.0.0")
        self.release(lib, "2.0.1")
        self.scan("d1", [{"package": api, "version": "1.0.0"}, {"package": lib, "version": "1.0.0"}], 1)
        self.advisory(lib, "1.0.0", "2.0.0")
        upgrades = self.plan(day=2, slots=3)
        self.assertNotIn((api, "2.0.0"), {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"})

    def test_l5_minimal_slots_and_joint_set_required(self):
        api = self.name("api")
        worker = self.name("worker")
        lib = self.name("lib")
        self.release(lib, "1.0.0")
        self.release(api, "1.0.0", requires=[{"package": lib, "range": {"introduced": None, "fixed": "1.1.0"}}])
        self.release(worker, "1.0.0", requires=[{"package": lib, "range": {"introduced": None, "fixed": "1.1.0"}}])
        self.release(api, "2.0.0", requires=[{"package": lib, "range": {"introduced": "1.1.0", "fixed": "2.0.0"}}])
        self.release(worker, "2.0.0", requires=[{"package": lib, "range": {"introduced": "1.1.0", "fixed": "2.0.0"}}])
        self.release(lib, "1.1.0")
        self.release(lib, "2.0.0")
        self.scan("d1", [{"package": api, "version": "1.0.0"}, {"package": worker, "version": "1.0.0"},
                         {"package": lib, "version": "1.0.0"}], 1)
        self.advisory(lib, "1.0.0", "1.1.0")
        upgrades = self.plan(day=2, slots=2)
        self.assertEqual(0, len(upgrades), upgrades)
        upgrades = self.plan(day=3, slots=3)
        selected = {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"}
        self.assertEqual({(api, "2.0.0"), (worker, "2.0.0"), (lib, "1.1.0")}, selected)

    def test_l4_incompatible_worker_version_is_not_chosen_with_three_slots(self):
        api = self.name("api")
        worker = self.name("worker")
        lib = self.name("lib")
        self.release(lib, "1.0.0")
        self.release(api, "1.0.0", requires=[{"package": lib, "range": {"introduced": None, "fixed": "1.1.0"}}])
        self.release(worker, "1.0.0", requires=[{"package": lib, "range": {"introduced": None, "fixed": "1.1.0"}}])
        self.release(api, "2.0.0", requires=[{"package": lib, "range": {"introduced": "1.1.0", "fixed": None}}])
        self.release(worker, "2.0.0", requires=[{"package": lib, "range": {"introduced": "1.1.0", "fixed": "2.0.0"}}])
        self.release(lib, "1.1.0")
        self.release(lib, "2.0.0")
        self.scan("d1", [{"package": api, "version": "1.0.0"}, {"package": worker, "version": "1.0.0"},
                         {"package": lib, "version": "1.0.0"}], 1)
        self.advisory(lib, "1.0.0", "1.1.0")
        upgrades = self.plan(day=2, slots=3)
        selected = {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"}
        self.assertNotIn((lib, "2.0.0"), selected)
        self.assertIn((lib, "1.1.0"), selected)

    def test_l6_as_of_validation_order_and_bounds(self):
        self.assertEqual(422, call("GET", "/exposures?limit=0&as_of=bad", "ops")[0])
        self.assertEqual(422, call("GET", "/exposures?after=bad&as_of=bad", "ops")[0])
        self.assertEqual(422, call("GET", "/exposures?as_of=-1", "ops")[0])
        self.assertEqual(422, call("GET", "/exposures?as_of=1.5", "ops")[0])
        self.assertEqual(422, call("GET", "/exposures?as_of=1", "ops")[0])
        self.assertEqual(422, call("GET", "/summary?as_of=1", "ops")[0])
        self.assertEqual(422, call("GET", "/deployments/d1?as_of=1", "ops")[0])

    def test_l6_historical_exposures_exploited_overdue_version_and_via(self):
        package = self.name()
        self.release(package, "1.0.0")
        self.release(package, "2.0.0")
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 2)
        advisory_id = self.name("a")
        self.advisory(package, "1.0.0", "2.0.0", day=3, severity=90, advisory_id=advisory_id)
        self.expect(call("POST", f"/advisories/{advisory_id}/exploited", "feed", {"day": 6}, self.name("k")), 200)
        self.scan("d1", [{"package": package, "version": "2.0.0"}], 12)
        self.expect(call("POST", "/deployments/d1/changes", "ops",
                         {"day": 12, "criticality": 2, "windows": list(range(7))}, self.name("k")), 200)
        self.assertEqual([], [row for row in self.exposures("?as_of=2") if row["advisory_id"] == advisory_id])
        row = next(row for row in self.exposures("?as_of=5") if row["advisory_id"] == advisory_id)
        self.assertEqual("1.0.0", row["version"])
        self.assertFalse(row["exploited"])
        self.assertFalse(row["overdue"])
        row = next(row for row in self.exposures("?as_of=6") if row["advisory_id"] == advisory_id)
        self.assertTrue(row["exploited"])
        row = next(row for row in self.exposures("?as_of=11") if row["advisory_id"] == advisory_id)
        self.assertTrue(row["overdue"])
        self.assertEqual([], [row for row in self.exposures("?as_of=12") if row["advisory_id"] == advisory_id])

    def test_l6_overdue_is_strictly_after_fix_by(self):
        package = self.name()
        self.release(package, "1.0.0")
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 1)
        advisory_id = self.name("a")
        self.advisory(package, "1.0.0", "2.0.0", day=2, severity=50, advisory_id=advisory_id)
        for day, expected in ((92, False), (93, True)):
            self.expect(call("POST", "/deployments/d1/changes", "ops",
                             {"day": day, "criticality": 2, "windows": list(range(7))}, self.name("k")), 200)
            row = next(row for row in self.exposures(f"?as_of={day}") if row["advisory_id"] == advisory_id)
            self.assertEqual(92, row["fix_by"])
            self.assertEqual(expected, row["overdue"])

    def test_l6_historical_summary_counts_and_risk(self):
        package = self.name()
        self.release(package, "1.0.0")
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 1)
        self.advisory(package, "1.0.0", "2.0.0", day=2, severity=50)
        summary = self.expect(call("GET", "/summary?as_of=2", "ops"), 200)
        self.assertEqual(2, summary["day"])
        self.assertEqual(1, summary["open_exposures"])
        self.assertEqual(0, summary["overdue"])
        self.assertEqual(0, summary["exploited_open"])
        self.assertEqual(2 * 50, summary["risk"])

    def test_l7_historical_deployment_criticality_windows_and_latest_scan(self):
        package = self.name()
        self.release(package, "1.0.0")
        self.release(package, "2.0.0")
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 2)
        self.expect(call("POST", "/deployments/d1/changes", "ops",
                         {"day": 5, "criticality": 5, "windows": [1]}, self.name("k")), 200)
        self.scan("d1", [{"package": package, "version": "2.0.0"}], 7)
        old = self.expect(call("GET", "/deployments/d1?as_of=3", "ops"), 200)["deployment"]
        self.assertEqual(2, old["criticality"])
        self.assertEqual(list(range(7)), old["windows"])
        self.assertEqual(2, old["last_scan_day"])
        self.assertEqual("1.0.0", old["packages"][0]["version"])
        middle = self.expect(call("GET", "/deployments/d1?as_of=6", "ops"), 200)["deployment"]
        self.assertEqual(5, middle["criticality"])
        self.assertEqual([1], middle["windows"])
        self.assertEqual(2, middle["last_scan_day"])
        new = self.expect(call("GET", "/deployments/d1?as_of=7", "ops"), 200)["deployment"]
        self.assertEqual(7, new["last_scan_day"])
        self.assertEqual("2.0.0", new["packages"][0]["version"])

    def test_l6_as_of_preserves_other_exposure_filters_and_pagination(self):
        first = self.name("a")
        second = self.name("b")
        for package in (first, second):
            self.release(package, "1.0.0", day=2)
            self.release(package, "2.0.0", day=2)
            self.advisory(package, "1.0.0", "2.0.0", day=2)
        self.scan("d1", [{"package": first, "version": "1.0.0"},
                         {"package": second, "version": "1.0.0"}], 2)
        payload = self.expect(call("GET", "/exposures?as_of=2&limit=1", "ops"), 200)
        self.assertEqual(1, len(payload["exposures"]))
        self.assertTrue(payload["has_more"])

    def test_l8_stage2_import_preserves_ecosystems_adds_no_requirements_and_raises_as_of_floor(self):
        repo = pathlib.Path(__file__).resolve().parents[2]
        data_dir = repo / ".scratch" / "verifier" / ("stage2-" + uuid.uuid4().hex[:12])
        data_dir.mkdir(parents=True, exist_ok=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = dict(os.environ, PORT=str(port), DATA_DIR=str(data_dir))
        process = subprocess.Popen(["node", str(repo / "stage-2" / "server.js")], env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(base + "/health", timeout=1) as response:
                    if response.status == 200:
                        break
            except (OSError, urllib.error.URLError):
                time.sleep(0.05)
        else:
            process.terminate()
            process.wait(timeout=5)
            self.fail("stage-2 service did not become healthy")
        try:
            self.expect(call("POST", "/_test/reset", body={
                "teams": [{"team_id": "t1", "token": TOKENS["team"]}],
                "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 2,
                                 "windows": list(range(7))}],
                "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"], "ops_token": TOKENS["ops"]}, base=base), 204)
            replay_key = self.name("replay")
            replay_body = {"ecosystem": "heron", "package": "lib", "version": "1.0", "day": 0}
            original = self.expect(call("POST", "/releases", "feed", replay_body, replay_key, base=base), 201)
            self.expect(call("POST", "/releases", "feed", {"ecosystem": "crane", "package": "lib",
                "version": "2.0", "day": 4}, self.name("k"), base=base), 201)
            document = self.expect(call("GET", "/_test/export", base=base), 200)
            self.assertEqual(204, call("POST", "/_test/import", body=document)[0])
            self.assertEqual(422, call("GET", "/exposures?as_of=3", "ops")[0])
            self.assertEqual(200, call("GET", "/exposures?as_of=4", "ops")[0])
            replayed = call("POST", "/releases", "feed", replay_body, replay_key)
            self.assertEqual((201, original), (replayed[0], replayed[2]))
            exported = self.expect(call("GET", "/_test/export"), 200)
            releases = exported.get("releases", [])
            if isinstance(releases, dict):
                releases = list(releases.values())
            self.assertTrue(releases)
            for release in releases:
                self.assertIn(release.get("ecosystem", "plain"), ("plain", "wren", "heron", "crane"))
                self.assertEqual([], release.get("requires", []))
            self.assertEqual({("heron", "lib"), ("crane", "lib")},
                             {(release.get("ecosystem", "plain"), release["package"]) for release in releases})
            self.scan("d1", [{"ecosystem": "heron", "package": "lib", "version": "1.0"},
                             {"ecosystem": "crane", "package": "lib", "version": "2.0"}], 4)
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l8_import_preserves_completed_responses(self):
        document = self.expect(call("GET", "/_test/export"), 200)
        first = call("POST", "/_test/import", body=document)
        self.assertEqual(204, first[0], first[2])
        replay = call("POST", "/_test/import", body=document)
        self.assertEqual((first[0], first[2]), (replay[0], replay[2]))

    def test_l9_policy_selects_oldest_allowed_closing_version_and_rewalks(self):
        client = self.name("client")
        library = self.name("lib")
        self.release(library, "1.0.0")
        self.release(library, "1.1.0")
        self.release(library, "2.0.0")
        self.release(client, "1.0.0", requires=[{"package": library, "range": {"introduced": "1.1.0", "fixed": "2.0.0"}}])
        self.scan("d1", [{"package": client, "version": "1.0.0"}, {"package": library, "version": "1.0.0"}], 1)
        self.advisory(library, "1.0.0", "1.1.0")
        upgrades = self.plan(day=2, slots=4)
        selected = {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"}
        self.assertIn((library, "1.1.0"), selected)
        self.assertNotIn((library, "2.0.0"), selected)

    def test_l9_policy_passes_over_exposure_with_no_allowed_closing_version(self):
        client = self.name("client")
        library = self.name("lib")
        self.release(library, "1.0.0")
        self.release(client, "1.0.0", requires=[{"package": library, "range": {"introduced": "2.0.0", "fixed": None}}])
        self.scan("d1", [{"package": client, "version": "1.0.0"}, {"package": library, "version": "1.0.0"}], 1)
        self.advisory(library, "1.0.0", "2.0.0")
        upgrades = self.plan(day=2, slots=4)
        self.assertNotIn((client, "2.0.0"), {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"})


    def test_l1_inherited_release_scan_exposure_summary_regression(self):
        package = self.name("legacy")
        self.release(package, "1.0.0")
        self.release(package, "2.0.0")
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 0)
        advisory_id = self.advisory(package, "1.0.0", "2.0.0", day=0)["advisory_id"]
        rows = [row for row in self.exposures() if row["advisory_id"] == advisory_id]
        self.assertEqual(1, len(rows))
        self.assertEqual(package, rows[0]["package"])
        self.assertEqual("1.0.0", rows[0]["version"])
        summary = self.expect(call("GET", "/summary", "ops"), 200)
        self.assertEqual(1, summary["open_exposures"])
        self.assertEqual(100, summary["risk"])

    def test_l2_release_with_requires_replays_exact_response(self):
        package = self.name("client")
        dependency = self.name("dependency")
        body = {"package": package, "version": "1.0.0", "day": 0,
                "requires": [{"package": dependency, "range": {"introduced": "1.0.0", "fixed": None}}]}
        key = self.name("replay")
        first = call("POST", "/releases", "feed", body, key)
        replay = call("POST", "/releases", "feed", body, key)
        self.assertEqual(201, first[0], first[2])
        self.assertEqual((first[0], first[2]), (replay[0], replay[2]))

    def test_l3_via_is_empty_when_cycle_has_no_top_level_package(self):
        first = self.name("cycle-a")
        second = self.name("cycle-b")
        self.release(first, "1.0.0", requires=[{"package": second,
            "range": {"introduced": None, "fixed": None}}])
        self.release(second, "1.0.0", requires=[{"package": first,
            "range": {"introduced": None, "fixed": None}}])
        self.scan("d1", [{"package": first, "version": "1.0.0"},
                         {"package": second, "version": "1.0.0"}], 0)
        advisory_id = self.name("cycle-advisory")
        self.advisory(first, "1.0.0", "2.0.0", day=0, advisory_id=advisory_id)
        row = next(row for row in self.exposures() if row["advisory_id"] == advisory_id)
        self.assertEqual([], row["via"])

    def test_l6_historical_via_uses_requirements_at_as_of(self):
        client = self.name("historical-client")
        library = self.name("historical-library")
        self.release(client, "1.0.0", requires=[{"package": library,
            "range": {"introduced": None, "fixed": None}}])
        self.release(client, "2.0.0")
        self.release(library, "1.0.0")
        self.scan("d1", [{"package": client, "version": "1.0.0"},
                         {"package": library, "version": "1.0.0"}], 1)
        advisory_id = self.name("historical-via")
        self.advisory(library, "1.0.0", "2.0.0", day=1, advisory_id=advisory_id)
        self.scan("d1", [{"package": client, "version": "2.0.0"},
                         {"package": library, "version": "1.0.0"}], 2)
        old = next(row for row in self.exposures("?as_of=1") if row["advisory_id"] == advisory_id)
        new = next(row for row in self.exposures("?as_of=2") if row["advisory_id"] == advisory_id)
        self.assertEqual([client], old["via"])
        self.assertEqual([library], new["via"])

    def test_l7_historical_deployment_without_scan_has_null_last_scan_day(self):
        deployment = self.expect(call("GET", "/deployments/d1?as_of=0", "ops"), 200)["deployment"]
        self.assertIsNone(deployment["last_scan_day"])
        self.assertEqual([], deployment["packages"])

    def test_l9_policy_fallback_adds_smallest_compatible_closing_set(self):
        client = self.name("fallback-client")
        library = self.name("fallback-library")
        self.release(client, "1.0.0", requires=[{"package": library,
            "range": {"introduced": None, "fixed": "1.1.0"}}])
        self.release(client, "2.0.0", requires=[{"package": library,
            "range": {"introduced": "1.1.0", "fixed": "2.0.0"}}])
        self.release(library, "1.0.0")
        self.release(library, "1.1.0")
        self.release(library, "2.0.0")
        self.scan("d1", [{"package": client, "version": "1.0.0"},
                         {"package": library, "version": "1.0.0"}], 0)
        self.advisory(library, "1.0.0", "1.1.0", day=0)
        upgrades = self.plan(day=1, slots=2)
        selected = {(item["package"], item["version"]) for item in upgrades if item["deployment_id"] == "d1"}
        self.assertEqual({(client, "2.0.0"), (library, "1.1.0")}, selected)

    def test_l8_stage2_import_freezes_historical_deployment_before_later_change(self):
        process, base = self.start_stage2()
        try:
            self.reset_stage2(base)
            self.expect(call("POST", "/releases", "feed", {"ecosystem": "heron", "package": "lib",
                "version": "1.0", "day": 0}, self.name("k"), base=base), 201)
            self.expect(call("POST", "/deployments/d1/scans", "scanner", {"day": 4,
                "packages": [{"ecosystem": "heron", "package": "lib", "version": "1.0"}]},
                self.name("k"), base=base), 200)
            document = self.expect(call("GET", "/_test/export", base=base), 200)
            self.assertEqual(204, call("POST", "/_test/import", body=document)[0])
            self.expect(call("POST", "/deployments/d1/changes", "ops",
                {"day": 6, "criticality": 5, "windows": [1]}, self.name("k")), 200)
            old = self.expect(call("GET", "/deployments/d1?as_of=4", "ops"), 200)["deployment"]
            self.assertEqual(2, old["criticality"])
            self.assertEqual(list(range(7)), old["windows"])
            self.assertEqual(4, old["last_scan_day"])
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l8_stage2_import_freezes_historical_exposures_and_summary(self):
        process, base = self.start_stage2()
        try:
            self.reset_stage2(base)
            for version in ("1.0.0", "2.0.0"):
                self.expect(call("POST", "/releases", "feed", {"package": "lib", "version": version,
                    "day": 0}, self.name("k"), base=base), 201)
            self.expect(call("POST", "/deployments/d1/scans", "scanner", {"day": 4,
                "packages": [{"package": "lib", "version": "1.0.0"}]}, self.name("k"), base=base), 200)
            advisory_id = self.name("imported-advisory")
            self.expect(call("POST", "/advisories", "feed", {"advisory_id": advisory_id,
                "package": "lib", "day": 4, "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                "severity": 50, "likelihood": 100}, self.name("k"), base=base), 201)
            document = self.expect(call("GET", "/_test/export", base=base), 200)
            self.assertEqual(204, call("POST", "/_test/import", body=document)[0])
            self.scan("d1", [{"package": "lib", "version": "2.0.0"}], 6)
            rows = [row for row in self.exposures("?as_of=4") if row["advisory_id"] == advisory_id]
            self.assertEqual(1, len(rows))
            self.assertEqual("1.0.0", rows[0]["version"])
            summary = self.expect(call("GET", "/summary?as_of=4", "ops"), 200)
            self.assertEqual(4, summary["day"])
            self.assertEqual(1, summary["open_exposures"])
            self.assertEqual(100, summary["risk"])
            self.assertEqual([], [row for row in self.exposures() if row["advisory_id"] == advisory_id])
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l8_imported_history_allows_later_advisory_for_same_package(self):
        first, second = self.import_then_add_same_package_advisory(BASE)
        payload = self.expect(call("GET", "/exposures?as_of=7", "ops"), 200)
        advisory_ids = {row["advisory_id"] for row in payload["exposures"]}
        self.assertIn(first, advisory_ids)
        self.assertIn(second, advisory_ids)

    def test_l8_imported_history_allows_later_advisory_after_restart(self):
        process, base, data_dir, port = self.start_stage3()
        try:
            first, second = self.import_then_add_same_package_advisory(base)
            process.terminate()
            process.wait(timeout=5)
            process, base, data_dir, port = self.start_stage3(data_dir, port)
            payload = self.expect(call("GET", "/exposures?as_of=7", "ops", base=base), 200)
            advisory_ids = {row["advisory_id"] for row in payload["exposures"]}
            self.assertIn(first, advisory_ids)
            self.assertIn(second, advisory_ids)
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l8_imported_advisory_reaches_later_scan_on_another_deployment(self):
        process, stage2_base = self.start_stage2()
        try:
            self.expect(call("POST", "/_test/reset", body={
                "teams": [{"team_id": "t1", "token": TOKENS["team"]}],
                "deployments": [
                    {"deployment_id": "d1", "team_id": "t1", "criticality": 2, "windows": list(range(7))},
                    {"deployment_id": "d2", "team_id": "t1", "criticality": 2, "windows": list(range(7))}],
                "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"],
                "ops_token": TOKENS["ops"]}, base=stage2_base), 204)
            self.expect(call("POST", "/releases", "feed", {"ecosystem": "heron", "package": "lib",
                "version": "1.0", "day": 0}, self.name("k"), base=stage2_base), 201)
            advisory_id = self.name("shared-imported-advisory")
            self.expect(call("POST", "/advisories", "feed", {"advisory_id": advisory_id,
                "ecosystem": "heron", "package": "lib", "day": 1,
                "ranges": [{"introduced": "1.0", "fixed": "2.0"}], "severity": 50,
                "likelihood": 100}, self.name("k"), base=stage2_base), 201)
            self.expect(call("POST", "/deployments/d1/scans", "scanner", {"day": 4,
                "packages": [{"ecosystem": "heron", "package": "lib", "version": "1.0"}]},
                self.name("k"), base=stage2_base), 200)
            document = self.expect(call("GET", "/_test/export", base=stage2_base), 200)
            self.assertEqual(204, call("POST", "/_test/import", body=document)[0])
            self.expect(call("POST", "/deployments/d2/scans", "scanner", {"day": 6,
                "packages": [{"ecosystem": "heron", "package": "lib", "version": "1.0"}]},
                self.name("k")), 200)
            rows = [row for row in self.exposures("?as_of=6") if row["advisory_id"] == advisory_id]
            self.assertEqual({"d1", "d2"}, {row["deployment_id"] for row in rows})
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l6_summary_overdue_and_exploited_overdue_counts_and_risk(self):
        ordinary = self.name("overdue")
        exploited = self.name("exploited-overdue")
        for package in (ordinary, exploited):
            self.release(package, "1.0.0", day=0)
            self.release(package, "2.0.0", day=0)
        self.scan("d1", [{"package": ordinary, "version": "1.0.0"},
                         {"package": exploited, "version": "1.0.0"}], 0)
        self.advisory(ordinary, "1.0.0", "2.0.0", day=0)
        exploited_id = self.advisory(exploited, "1.0.0", "2.0.0", day=0)["advisory_id"]
        self.expect(call("POST", f"/advisories/{exploited_id}/exploited", "feed",
                         {"day": 1}, self.name("k")), 200)
        self.expect(call("POST", "/deployments/d1/changes", "ops",
                         {"day": 91, "criticality": 2, "windows": list(range(7))}, self.name("k")), 200)
        for query in ("", "?as_of=91"):
            summary = self.expect(call("GET", "/summary" + query, "ops"), 200)
            self.assertEqual(2, summary["open_exposures"])
            self.assertEqual(2, summary["overdue"])
            self.assertEqual(1, summary["exploited_open"])
            self.assertEqual(5500, summary["risk"])

    def test_l6_summary_overdue_boundary_is_strictly_after_fix_by(self):
        package = self.name("summary-boundary")
        self.release(package, "1.0.0", day=0)
        self.scan("d1", [{"package": package, "version": "1.0.0"}], 0)
        self.advisory(package, "1.0.0", "2.0.0", day=0)
        for day, overdue, risk in ((90, 0, 100), (91, 1, 500)):
            self.expect(call("POST", "/deployments/d1/changes", "ops",
                {"day": day, "criticality": 2, "windows": list(range(7))}, self.name("k")), 200)
            summary = self.expect(call("GET", f"/summary?as_of={day}", "ops"), 200)
            self.assertEqual(overdue, summary["overdue"])
            self.assertEqual(risk, summary["risk"])

    def test_l5_plan_does_not_treat_fix_by_day_as_overdue_for_ordering(self):
        boundary = self.name("z-boundary")
        other = self.name("a-other")
        for package in (boundary, other):
            self.release(package, "1.0.0", day=0)
            self.release(package, "2.0.0", day=0)
        self.scan("d1", [{"package": boundary, "version": "1.0.0"},
                         {"package": other, "version": "1.0.0"}], 0)
        self.advisory(boundary, "1.0.0", "2.0.0", day=0, advisory_id=f"z-{self.ns}")
        self.advisory(other, "1.0.0", "2.0.0", day=1, advisory_id=f"a-{self.ns}")
        upgrades = self.plan(day=90, slots=1)
        self.assertEqual({other}, {item["package"] for item in upgrades})

    def test_l5_plan_counts_exploited_on_plan_day_for_ordering(self):
        exploited = self.name("z-exploited")
        other = self.name("a-other")
        for package in (exploited, other):
            self.release(package, "1.0.0", day=0)
            self.release(package, "2.0.0", day=0)
        self.scan("d1", [{"package": exploited, "version": "1.0.0"},
                         {"package": other, "version": "1.0.0"}], 0)
        exploited_id = f"z-{self.ns}"
        self.advisory(exploited, "1.0.0", "2.0.0", day=0, advisory_id=exploited_id)
        self.advisory(other, "1.0.0", "2.0.0", day=0, advisory_id=f"a-{self.ns}")
        self.expect(call("POST", f"/advisories/{exploited_id}/exploited", "feed",
                         {"day": 90}, self.name("k")), 200)
        upgrades = self.plan(day=90, slots=1)
        self.assertEqual({exploited}, {item["package"] for item in upgrades})

    def test_l1_already_planned_refusal_replays_exactly_after_restart(self):
        process, base, data_dir, port = self.start_stage3()
        try:
            self.expect(call("POST", "/_test/reset", body={
                "teams": [{"team_id": "t1", "token": TOKENS["team"]}],
                "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 2,
                                 "windows": list(range(7))}],
                "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"],
                "ops_token": TOKENS["ops"]}, base=base), 204)
            body = {"day": 1, "slots": 1}
            self.expect(call("POST", "/plans", "ops", body, self.name("first"), base=base), 201)
            refusal_key = self.name("refusal")
            refusal = call("POST", "/plans", "ops", body, refusal_key, base=base)
            self.assertEqual(409, refusal[0], refusal[2])
            self.assertEqual("already_planned", error_code(refusal[2]))
            self.expect(call("POST", "/releases", "feed", {"package": self.name("later"),
                "version": "1.0.0", "day": 3}, self.name("k"), base=base), 201)
            replay = call("POST", "/plans", "ops", body, refusal_key, base=base)
            self.assertEqual((refusal[0], refusal[2]), (replay[0], replay[2]))
            process.terminate()
            process.wait(timeout=5)
            process, base, data_dir, port = self.start_stage3(data_dir, port)
            replay = call("POST", "/plans", "ops", body, refusal_key, base=base)
            self.assertEqual((refusal[0], refusal[2]), (replay[0], replay[2]))
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l10_service_health_smoke(self):
        self.assertEqual(200, call("GET", "/health")[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
