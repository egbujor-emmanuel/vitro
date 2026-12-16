"""Independent Stage 2 suite; stdlib API tests plus Playwright browser checks.
Run: EXPOSURE_BASE_URL=http://127.0.0.1:8080 python3 verification/test_stage2.py -v
"""
import copy
import html.parser
import json
import os
import pathlib
import re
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
ECOS = ("plain", "wren", "heron", "crane")
STAGE1_EXPORT = {
    "fmt": "exposure-stage1-v1",
    "highest_day": 0,
    "feed_token": "feed",
    "scanner_token": "scanner",
    "ops_token": "ops",
    "teams": {},
    "deployments": {},
    "releases": {},
    "advisories": {},
    "plans": {},
    "exposures": [],
    "used_tokens": {"feed": True, "scanner": True, "ops": True},
    "idempotency": {},
    "applied_seq": 0,
    "pkgIndex": {},
    "exportHash": "36056abc39cd66055391700ccd410d611ec936159c26ee6464e947cb70a9cba3"
}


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
    req = urllib.request.Request((base or BASE) + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            status, hdrs, raw = response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        status, hdrs, raw = error.code, dict(error.headers), error.read()
    try:
        payload = json.loads(raw) if raw else None
    except (ValueError, UnicodeDecodeError):
        payload = raw.decode("utf-8", "replace")
    return status, hdrs, payload


def code(payload):
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        return payload["error"].get("code")
    return payload.get("error", payload.get("code", payload.get("detail"))) if isinstance(payload, dict) else payload


class C(unittest.TestCase):
    maxDiff = None

    def start_stage1(self):
        repo = pathlib.Path(__file__).resolve().parents[2]
        data_dir = repo / ".scratch" / "verifier" / ("a3-stage1-" + uuid.uuid4().hex[:12])
        data_dir.mkdir(parents=True, exist_ok=True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = dict(os.environ, PORT=str(port), DATA_DIR=str(data_dir))
        process = subprocess.Popen(["node", str(repo / "stage-1" / "server.js")], env=env,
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
        self.fail("stage-1 service did not become healthy")

    def setUp(self):
        self.ns = uuid.uuid4().hex[:12]
        self._dep_count = 0
        self._plan_day = 0
        self.slots = 10
        deployments = [{"deployment_id": f"d{i}", "team_id": "t1", "criticality": 1,
                        "windows": list(range(7))} for i in range(24)]
        self.status(call("POST", "/_test/reset", body={
            "teams": [{"team_id": "t1", "token": TOKENS["team"]}],
            "deployments": deployments,
            "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"],
            "ops_token": TOKENS["ops"]}), 204)

    def name(self, prefix="p"):
        return f"{prefix}-{self.ns}-{uuid.uuid4().hex[:5]}"

    def status(self, result, expected):
        self.assertEqual(expected, result[0], result[2])
        return result[2]

    def invalid(self, result):
        self.assertEqual(422, result[0], result[2])
        self.assertEqual("validation_failed", code(result[2]), result[2])

    def release(self, eco, package, version, day=0):
        return self.status(call("POST", "/releases", "feed",
                                {"ecosystem": eco, "package": package, "version": version, "day": day},
                                self.name("k")), 201)

    def deployment(self, packages=(), slots=10):
        dep = f"d{self._dep_count}"
        self._dep_count += 1
        self.slots = slots
        return dep

    def scan(self, dep, packages, day=0):
        return self.status(call("POST", f"/deployments/{dep}/scans", "scanner",
                                {"day": day, "packages": packages}, self.name("k")), 200)

    def advisory(self, eco, package, introduced, fixed, **extra):
        aid = self.name("a")
        body = {"advisory_id": aid, "ecosystem": eco, "package": package, "day": 0,
                "ranges": [{"introduced": introduced, "fixed": fixed}],
                "severity": 50, "likelihood": 100, **extra}
        self.status(call("POST", "/advisories", "feed", body, self.name("k")), 201)
        return aid

    def plan(self, day=0, slots=None):
        payload = self.status(call("POST", "/plans", "ops",
                                   {"day": day, "slots": self.slots if slots is None else slots},
                                   self.name("k")), 201)
        return payload.get("plan", payload)["upgrades"]

    def fixture(self, eco, old, new, slots=10):
        package, dep = self.name(), self.deployment(slots=slots)
        self.release(eco, package, old)
        self.release(eco, package, new)
        self.scan(dep, [{"ecosystem": eco, "package": package, "version": old}])
        aid = self.advisory(eco, package, old, new)
        return package, dep, aid

    def oldest(self, eco, old, candidates, expected):
        self._plan_day += 1
        day = self._plan_day
        package, dep = self.name(), self.deployment()
        self.release(eco, package, old, day)
        for version in candidates:
            self.release(eco, package, version, day)
        self.scan(dep, [{"ecosystem": eco, "package": package, "version": old}], day)
        self.advisory(eco, package, old, expected, day=day)
        got = [u for u in self.plan(day) if u["deployment_id"] == dep]
        self.assertEqual(1, len(got), got)
        self.assertEqual((eco, package, expected), (got[0]["ecosystem"], got[0]["package"], got[0]["version"]))


class Ecosystem(C):
    def test_l1_default_validation_and_identity(self):
        for bad in ("npm", "", "PLAIN", None, 1, [], {}):
            with self.subTest(bad=bad):
                self.invalid(call("POST", "/releases", "feed",
                                  {"ecosystem": bad, "package": self.name(), "version": "1.2.3", "day": 0}))
        package = self.name()
        made = self.status(call("POST", "/releases", "feed", {"package": package, "version": "1.2.3", "day": 0}), 201)
        self.assertEqual("plain", made["release"]["ecosystem"])
        package = self.name("shared")
        versions = dict(zip(ECOS, ("1.2.3", "1.2.3-rc.1", "2.0rc1", "2:1.0~rc1-2")))
        for eco, version in versions.items():
            self.release(eco, package, version)
        for eco, version in versions.items():
            got = self.status(call("POST", "/yanks", "feed", {"ecosystem": eco, "package": package,
                                  "version": version, "day": 1}, self.name("k")), 200)
            self.assertEqual((eco, version), (got["yank"]["ecosystem"], got["yank"]["version"]))

    def test_l1_scan_advisory_and_filter_validation(self):
        dep = self.deployment()
        self.invalid(call("POST", f"/deployments/{dep}/scans", "scanner", {"day": 0,
                    "packages": [{"ecosystem": "bad", "package": "p", "version": "1.2.3"}]}))
        self.invalid(call("POST", "/advisories", "feed", {"advisory_id": self.name("a"), "ecosystem": "bad",
                    "package": "p", "day": 0, "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}]}))
        self.invalid(call("GET", "/exposures?ecosystem=bad", "ops"))

    def test_l1_exposure_filter_and_package_order(self):
        p1, d1, a1 = self.fixture("heron", "1.0", "2.0")
        _, d2, _ = self.fixture("crane", "1.0", "2.0")
        payload = self.status(call("GET", "/exposures?ecosystem=heron", "ops"), 200)
        rows = payload.get("exposures", payload)
        self.assertTrue(any(r["deployment_id"] == d1 and r["advisory_id"] == a1 for r in rows))
        self.assertFalse(any(r["deployment_id"] == d2 for r in rows))
        self.assertTrue(all(r["ecosystem"] == "heron" for r in rows))
        dep = self.deployment()
        packages = [{"ecosystem": e, "package": p, "version": "1.0"} for e, p in
                    (("wren", "a"), ("crane", "z"), ("crane", "a"), ("heron", "a"))]
        packages[0]["version"] = "1.0.0"
        for item in packages:
            self.release(item["ecosystem"], item["package"], item["version"])
        self.scan(dep, packages)
        made = self.status(call("GET", f"/deployments/{dep}", "ops"), 200)
        self.assertEqual([("crane", "a"), ("crane", "z"), ("heron", "a"), ("wren", "a")],
                         [(p["ecosystem"], p["package"]) for p in made["deployment"]["packages"]])


class Versions(C):
    VALID = {
        "plain": ("0.0.0", "1.2.3", "999999999.0.10"),
        "wren": ("1.4.0", "1.4.0-rc.2", "1.4.0+exp.7", "1.4.0-rc.2+exp.7", "0.0.0-0", "1.0.0-a-b.Z+00"),
        "heron": ("2.0", "1.4.2", "1!0.3", "2.0rc1", "2.0.post3", "3.1.dev0", "0.0.0.0.0"),
        "crane": ("1.2", "1.2-3", "2:0.9~rc1-1", "1.10+dfsg.1", "0", "1.0-000000000"),
    }
    INVALID = {
        "plain": ("1", "1.2", "1.2.3.4", "01.2.3", "1.02.3", "1.2.03", "1.2.-1", "1.2.3-rc1", "1..3", "9999999999.0.0", ""),
        "wren": ("1.4", "01.4.0", "1.4.0-", "1.4.0+", "1.4.0-rc..1", "1.4.0-rc.01", "1.4.0-9999999999", "1.4.0+meta_data", "1.4.0+meta..x", ""),
        "heron": ("1!2!3.0", "1.2.3.4.5.6", "1.2post3", "1.2.post", "1.2rc", "1.2c1", "1.2.a1", "1.2rc1.post2", "01!1.2", "1.02", ""),
        "crane": (".1", "a1", "", "1.0-", ":1.0", "01:1.0", "1:2:3", "1.0_1", "1.0-1234567890", "1234567890.0", "1.0+dfsg!"),
    }

    def grammar(self, eco):
        for version in self.VALID[eco]:
            with self.subTest(eco=eco, version=version, valid=True):
                made = self.release(eco, self.name(), version)
                self.assertEqual(version, made["release"]["version"])
        for version in self.INVALID[eco]:
            with self.subTest(eco=eco, version=version, valid=False):
                self.invalid(call("POST", "/releases", "feed",
                                  {"ecosystem": eco, "package": self.name(), "version": version, "day": 0}))

    def test_l2_length_and_original_text(self):
        self.release("wren", self.name(), "1.0.0+" + "x" * 58)  # exactly 64
        self.invalid(call("POST", "/releases", "feed", {"ecosystem": "wren", "package": self.name(),
                                                        "version": "1.0.0+" + "x" * 59, "day": 0}))
        for eco in ECOS:
            self.invalid(call("POST", "/releases", "feed", {"ecosystem": eco, "package": self.name(),
                                                            "version": "x" * 65, "day": 0}))

    def test_l2_scan_and_range_ecosystem_syntax(self):
        dep = self.deployment()
        self.release("heron", "p", "1!2.0")
        made = self.scan(dep, [{"ecosystem": "heron", "package": "p", "version": "1!2.0"}])
        self.assertEqual("1!2.0", made.get("deployment", made)["packages"][0]["version"])
        for eco, bad in (("heron", "1.2.3.4.5.6"), ("wren", "1.2.3-01"), ("crane", "a1"), ("plain", "1.2")):
            self.invalid(call("POST", f"/deployments/{dep}/scans", "scanner", {"day": 0,
                         "packages": [{"ecosystem": eco, "package": "p", "version": bad}]}))
        for eco, low, high in (("heron", "1.0", "2.0"), ("wren", "1.0.0-rc.1", "1.0.0"), ("crane", "1.0~rc1", "1.0")):
            self.advisory(eco, self.name(), low, high)
        for eco in ECOS:
            self.invalid(call("POST", "/advisories", "feed", {"advisory_id": self.name("a"), "ecosystem": eco,
                        "package": self.name(), "day": 0, "ranges": [{"introduced": "bad", "fixed": "bad"}]}))

    def test_l3_plain_grammar_and_numeric_order(self):
        self.grammar("plain")
        self.oldest("plain", "1.9.9", ["1.10.0", "2.0.0"], "1.10.0")

    def test_l4_wren_grammar_and_comparison(self):
        self.grammar("wren")
        self.oldest("wren", "1.0.0-alpha", ["1.0.0-1", "1.0.0"], "1.0.0-1")
        self.oldest("wren", "1.0.0-rc.1", ["1.0.0-rc.2", "1.0.0"], "1.0.0-rc.2")
        package = self.name()
        self.release("wren", package, "1.0.0+one", self._plan_day)
        got = self.status(call("POST", "/yanks", "feed", {"ecosystem": "wren", "package": package,
                              "version": "1.0.0+two", "day": self._plan_day}, self.name("k")), 200)
        self.assertEqual("1.0.0+one", got["yank"]["version"])

    def test_l5_heron_grammar_epoch_padding_suffix(self):
        self.grammar("heron")
        for old, candidates, expected in (("1.0.dev0", ["1.0a1", "1.0"], "1.0a1"),
                ("1.0a1", ["1.0b1", "1.0"], "1.0b1"), ("1.0rc1", ["1.0", "1.0.post1"], "1.0"),
                ("1.0", ["1.0.post1", "1!0.0"], "1.0.post1"), ("0.9", ["1.0", "1.0.0.1"], "1.0")):
            self.oldest("heron", old, candidates, expected)

    def test_l5_heron_epoch_boundary(self):
        self.oldest("heron", "1.0", ["1!0.1"], "1!0.1")

    def test_l6_crane_grammar_epoch_revision_specials(self):
        self.grammar("crane")
        for old, candidates, expected in (("1.0~rc1", ["1.0", "1:0.1"], "1.0"),
                ("1.0", ["1.0-1", "1.0.1"], "1.0-1"), ("1.0", ["1.0+dfsg.1", "1.0.1"], "1.0+dfsg.1")):
            self.oldest("crane", old, candidates, expected)

    def test_l6_crane_tilde_boundary(self):
        self.oldest("crane", "1.0~rc1", ["1.0"], "1.0")
        self.oldest("crane", "1.0~", ["1.0"], "1.0")
        self.oldest("crane", "1.0~rc1", ["1.0rc1", "1.0"], "1.0rc1")


class Yanks(C):
    def test_l8_semantic_release_original_text_conflicts(self):
        for eco, released, requested in (("heron", "2.0", "2.0.0"), ("wren", "1.4.0+one", "1.4.0+two"), ("crane", "1.2", "1.2-0")):
            package = self.name()
            self.release(eco, package, released, day=9)
            got = self.status(call("POST", "/yanks", "feed", {"ecosystem": eco, "package": package,
                                  "version": requested, "day": 9}, self.name("k")), 200)
            self.assertEqual({"ecosystem": eco, "package": package, "version": released, "day": 9}, got["yank"])
            again = call("POST", "/yanks", "feed", {"ecosystem": eco, "package": package,
                                                    "version": requested, "day": 10}, self.name("k"))
            self.assertEqual((409, "already_yanked"), (again[0], code(again[2])))
        unknown = call("POST", "/yanks", "feed", {"ecosystem": "heron", "package": self.name(),
                                                  "version": "9.9", "day": 9}, self.name("k"))
        self.assertEqual((409, "unknown_release"), (unknown[0], code(unknown[2])))

    def test_l8_duplicate_yank_uses_semantic_identity(self):
        package = self.name()
        self.release("heron", package, "2.0", day=9)
        self.status(call("POST", "/yanks", "feed", {"ecosystem": "heron", "package": package,
                              "version": "2.0", "day": 9}, self.name("k")), 200)
        again = call("POST", "/yanks", "feed", {"ecosystem": "heron", "package": package,
                                                "version": "2.0.0", "day": 10}, self.name("k"))
        self.assertEqual((409, "already_yanked"), (again[0], code(again[2])))

    def test_l8_auth_validation_idempotency(self):
        package = self.name()
        self.release("heron", package, "2.0")
        body = {"ecosystem": "heron", "package": package, "version": "2.0.0", "day": 9}
        self.assertEqual(401, call("POST", "/yanks", body=body)[0])
        self.assertEqual(403, call("POST", "/yanks", "team", body)[0])
        self.invalid(call("POST", "/yanks", "feed", {**body, "version": "bad"}, self.name("k")))
        key = self.name("k")
        first = call("POST", "/yanks", "feed", body, key)
        self.assertEqual(first, call("POST", "/yanks", "feed", body, key))
        self.assertEqual(409, call("POST", "/yanks", "feed", {**body, "day": 10}, key)[0])

    def test_l9_yanked_not_planned_but_scannable(self):
        package, dep, _ = self.fixture("heron", "1.0", "2.0")
        self.status(call("POST", "/yanks", "feed", {"ecosystem": "heron", "package": package,
                                                    "version": "2.0", "day": 0}, self.name("k")), 200)
        self.assertFalse(any(u["deployment_id"] == dep for u in self.plan()))
        self.scan(dep, [{"ecosystem": "heron", "package": package, "version": "2.0"}], 2)


class Plans(C):
    def test_l7_shared_nonplain_slots_plain_individual(self):
        for eco, released, equivalent in (("heron", "2.0", "2.0.0"), ("crane", "2.0", "2.0-0")):
            self.setUp()
            package = self.name()
            self.release(eco, package, "1.0")
            self.release(eco, package, released)
            deps = [self.deployment(slots=1) for _ in range(2)]
            for dep in deps:
                self.scan(dep, [{"ecosystem": eco, "package": package, "version": "1.0"}])
            self.advisory(eco, package, "1.0", equivalent)
            got = [u for u in self.plan() if u["deployment_id"] in deps]
            self.assertEqual(set(deps), {u["deployment_id"] for u in got})
        self.setUp()
        package = self.name()
        self.release("plain", package, "1.0.0")
        self.release("plain", package, "2.0.0")
        deps = [self.deployment(slots=1) for _ in range(2)]
        for dep in deps:
            self.scan(dep, [{"ecosystem": "plain", "package": package, "version": "1.0.0"}])
        self.advisory("plain", package, "1.0.0", "2.0.0")
        self.assertEqual(1, len([u for u in self.plan() if u["deployment_id"] in deps]))

    def test_l18_pass_unresolvable_and_released_text(self):
        _, blocked, _ = self.fixture("heron", "1.0", "2.0")
        package = self.status(call("GET", "/exposures", "ops"), 200)  # independent read before mutation
        self.assertIsNotNone(package)
        # Yank the only closing release for the blocked fixture, leaving a later exposure actionable.
        rows = package.get("exposures", package)
        row = next(r for r in rows if r["deployment_id"] == blocked)
        self.status(call("POST", "/yanks", "feed", {"ecosystem": "heron", "package": row["package"],
                                                    "version": "2.0", "day": 0}, self.name("k")), 200)
        _, ok, _ = self.fixture("heron", "1.0", "2.0")
        upgrades = self.plan()
        self.assertFalse(any(u["deployment_id"] == blocked for u in upgrades))
        self.assertTrue(any(u["deployment_id"] == ok and u["version"] == "2.0" for u in upgrades))

    def test_l18_slot_cap_reuses_already_selected_closing_release(self):
        d1, d2 = self.deployment(slots=1), self.deployment(slots=1)
        package = self.name("libz")
        for version in ("1.0", "1.6", "1.8", "2.0"):
            self.release("heron", package, version)
        aid = self.name("a")
        self.status(call("POST", "/advisories", "feed", {"advisory_id": aid,
            "ecosystem": "heron", "package": package, "day": 0,
            "ranges": [{"introduced": None, "fixed": "1.5"},
                       {"introduced": "1.7", "fixed": "2.0"}],
            "severity": 95, "likelihood": 100}, self.name("k")), 201)
        self.scan(d1, [{"ecosystem": "heron", "package": package, "version": "1.8"}])
        self.scan(d2, [{"ecosystem": "heron", "package": package, "version": "1.0"}])
        got = [u for u in self.plan(day=0, slots=1) if u["deployment_id"] in (d1, d2)]
        self.assertEqual({(d1, "2.0"), (d2, "2.0")},
                         {(u["deployment_id"], u["version"]) for u in got}, got)

    def test_l19_plain_regression_flow(self):
        package, dep, aid = self.fixture("plain", "1.0.0", "2.0.0")
        payload = self.status(call("GET", "/exposures", "ops"), 200)
        row = next(r for r in payload.get("exposures", payload) if r["deployment_id"] == dep and r["advisory_id"] == aid)
        self.assertEqual(("plain", package, "1.0.0"), (row["ecosystem"], row["package"], row["version"]))
        self.assertIsInstance(self.status(call("GET", "/summary", "ops"), 200), dict)
        upgrade = next(u for u in self.plan() if u["deployment_id"] == dep)
        self.assertEqual(("plain", package, "2.0.0"), (upgrade["ecosystem"], upgrade["package"], upgrade["version"]))


class Freezes(C):
    def test_l10_auth_hiding_bounds_idempotency(self):
        dep = self.deployment()
        body = {"deployment_id": dep, "from": 12, "until": 15, "day": 10}
        self.assertEqual(401, call("POST", "/freezes", body=body)[0])
        made = call("POST", "/freezes", "ops", body, self.name("k"))
        self.assertEqual(201, made[0], made[2])
        self.assertEqual(body, made[2]["freeze"])
        self.assertIn(call("POST", "/freezes", "team", body, self.name("k"))[0], (201, 404))
        for start, end, day in ((9, 10, 10), (12, 11, 10)):
            self.invalid(call("POST", "/freezes", "ops", {"deployment_id": dep, "from": start,
                                                        "until": end, "day": day}, self.name("k")))
        hidden = call("POST", "/freezes", "team", {"deployment_id": self.name("missing"),
                                                   "from": 1, "until": 2, "day": 0}, self.name("k"))
        self.assertEqual((404, "not_found"), (hidden[0], code(hidden[2])))
        own, key = self.deployment(), self.name("k")
        idem = {"deployment_id": own, "from": 2, "until": 3, "day": 1}
        first = call("POST", "/freezes", "ops", idem, key)
        self.assertEqual(first, call("POST", "/freezes", "ops", idem, key))
        self.assertEqual(409, call("POST", "/freezes", "ops", {**idem, "until": 4}, key)[0])

    def test_l11_inclusive_freeze_overrides_window(self):
        _, dep, _ = self.fixture("heron", "1.0", "2.0")
        self.status(call("POST", "/freezes", "ops", {"deployment_id": dep, "from": 2,
                                                    "until": 4, "day": 1}, self.name("k")), 201)
        for day in (2, 3, 4):
            self.assertFalse(any(u["deployment_id"] == dep for u in self.plan(day)))
        self.assertTrue(any(u["deployment_id"] == dep for u in self.plan(5)))


class Import(C):
    def test_l12_genuine_stage1_multi_advisory_import_preserves_state(self):
        stage1_base, process = self.start_stage1()
        try:
            self.assertEqual(204, call("POST", "/_test/reset", body={
                "teams": [{"team_id": "t1", "token": TOKENS["team"]}], "deployments": [],
                "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"],
                "ops_token": TOKENS["ops"]}, base=stage1_base)[0])
            for version in ("1.0.0", "2.0.0"):
                self.assertEqual(201, call("POST", "/releases", "feed", {
                    "package": "p", "version": version, "day": 0},
                    self.name("k"), base=stage1_base)[0])
            for advisory_id, package in (("Z9", "p"), ("A1", "p"), ("B2", "q")):
                self.assertEqual(201, call("POST", "/advisories", "feed", {
                    "advisory_id": advisory_id, "package": package,
                    "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                    "severity": 50, "likelihood": 100, "day": 0},
                    self.name("k"), base=stage1_base)[0])
            document = self.status(call("GET", "/_test/export", base=stage1_base), 200)
            self.assertEqual(["Z9", "A1"], document["pkgIndex"]["p"])
            self.assertEqual(["B2"], document["pkgIndex"]["q"])
            stage1_exposures = self.status(call("GET", "/exposures", "ops", base=stage1_base), 200)
            stage1_summary = self.status(call("GET", "/summary", "ops", base=stage1_base), 200)
            self.assertEqual(204, call("POST", "/_test/import", body=document)[0])
            self.assertEqual(stage1_exposures, self.status(call("GET", "/exposures", "ops"), 200))
            self.assertEqual(stage1_summary, self.status(call("GET", "/summary", "ops"), 200))
            for advisory_id in ("Z9", "A1", "B2"):
                self.status(call("GET", f"/advisories/{advisory_id}", "ops"), 200)
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l12_genuine_stage1_two_package_advisory_import_preserves_state(self):
        stage1_base, process = self.start_stage1()
        try:
            self.assertEqual(204, call("POST", "/_test/reset", body={
                "teams": [{"team_id": "t1", "token": TOKENS["team"]}], "deployments": [],
                "feed_token": TOKENS["feed"], "scanner_token": TOKENS["scanner"],
                "ops_token": TOKENS["ops"]}, base=stage1_base)[0])
            for package in ("q", "r"):
                for version in ("1.0.0", "2.0.0"):
                    self.assertEqual(201, call("POST", "/releases", "feed", {
                        "package": package, "version": version, "day": 0},
                        self.name("k"), base=stage1_base)[0])
            for advisory_id, package in (("B2", "q"), ("C3", "r")):
                self.assertEqual(201, call("POST", "/advisories", "feed", {
                    "advisory_id": advisory_id, "package": package,
                    "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                    "severity": 50, "likelihood": 100, "day": 0},
                    self.name("k"), base=stage1_base)[0])
            document = self.status(call("GET", "/_test/export", base=stage1_base), 200)
            self.assertEqual(["B2"], document["pkgIndex"]["q"])
            self.assertEqual(["C3"], document["pkgIndex"]["r"])
            stage1_exposures = self.status(call("GET", "/exposures", "ops", base=stage1_base), 200)
            stage1_summary = self.status(call("GET", "/summary", "ops", base=stage1_base), 200)
            imported = call("POST", "/_test/import", body=document)
            self.assertEqual(204, imported[0], imported[2])
            self.assertEqual(stage1_exposures, self.status(call("GET", "/exposures", "ops"), 200))
            self.assertEqual(stage1_summary, self.status(call("GET", "/summary", "ops"), 200))
            for advisory_id in ("B2", "C3"):
                self.status(call("GET", f"/advisories/{advisory_id}", "ops"), 200)
        finally:
            process.terminate()
            process.wait(timeout=5)

    def test_l12_malformed_stage1_document_rejected_without_state_change(self):
        documents = [
            {"fmt": "exposure-stage1-v1", "highest_day": 0, "feed_token": "af",
             "scanner_token": "as", "ops_token": "attacker-ops", "teams": {"t1": "at"},
             "deployments": {}, "releases": {}, "advisories": {}, "plans": {}, "exposures": []},
            {key: value for key, value in copy.deepcopy(STAGE1_EXPORT).items() if key != "exportHash"}
        ]
        for document in documents:
            with self.subTest(keys=sorted(document)):
                before = self.status(call("GET", "/_test/export"), 200)
                self.invalid(call("POST", "/_test/import", body=document))
                after = self.status(call("GET", "/_test/export"), 200)
                self.assertEqual(before, after)
                self.assertEqual(200, call("GET", "/summary", "ops")[0])
                self.assertEqual(401, call("GET", "/summary", token="attacker-ops")[0])

    def test_l12_stage1_stale_hash_rejected_without_state_change(self):
        before = self.status(call("GET", "/_test/export"), 200)
        document = copy.deepcopy(STAGE1_EXPORT)
        document["ops_token"] = "attacker-ops"
        self.invalid(call("POST", "/_test/import", body=document))
        after = self.status(call("GET", "/_test/export"), 200)
        self.assertEqual(before, after)
        self.assertEqual(200, call("GET", "/summary", "ops")[0])
        self.assertEqual(401, call("GET", "/summary", token="attacker-ops")[0])

    def test_l12_stage1_document_plain_quarter_and_replay(self):
        exported = self.status(call("GET", "/_test/export"), 200)
        document = exported.get("export", exported)
        self.assertIsInstance(document, dict)
        quarter = document.get("quarter")
        imported = self.status(call("POST", "/_test/import", "ops", document), 204)
        self.assertEqual(imported, self.status(call("POST", "/_test/import", "ops", document), 204))
        after = self.status(call("GET", "/_test/export"), 200)
        if quarter is not None:
            self.assertEqual(quarter, after.get("quarter"))
        for release in after.get("releases", []):
            self.assertEqual("plain", release.get("ecosystem", "plain"))


class Parser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.resources, self.options = [], [], []
        self.select = False

    def handle_starttag(self, tag, attrs_list):
        attrs = dict(attrs_list)
        testid = attrs.get("data-testid")
        if testid:
            self.ids.append(testid)
        if tag in ("script", "img") and attrs.get("src"):
            self.resources.append(attrs["src"])
        if tag == "link" and attrs.get("href"):
            self.resources.append(attrs["href"])
        if tag == "select" and testid == "exposures-ecosystem":
            self.select = True
        if tag == "option" and self.select:
            self.options.append(attrs.get("value", ""))

    def handle_endtag(self, tag):
        if tag == "select":
            self.select = False


class Dashboard(C):
    def test_l13_unauthenticated_self_contained(self):
        status, headers, body = call("GET", "/dashboard")
        self.assertEqual(200, status)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        parser = Parser()
        parser.feed(body)
        self.assertTrue({"dashboard-token", "dashboard-open", "dashboard-refresh", "exposures-ecosystem"} <= set(parser.ids))
        for resource in parser.resources:
            self.assertEqual(urllib.parse.urlparse(BASE).netloc,
                             urllib.parse.urlparse(urllib.parse.urljoin(BASE, resource)).netloc)
        self.assertNotRegex(body, r"<script[^>]+src=[\"']https?://")

    def test_l16_static_filter_when_server_rendered(self):
        body = call("GET", "/dashboard")[2]
        parser = Parser()
        parser.feed(body)
        if parser.options:
            self.assertEqual(["", *ECOS], parser.options)

    def test_l14_dashboard_displays_exactly_fifty_of_more_than_fifty(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            self.fail("Playwright with Chromium is required for dashboard verification: " + str(error))
        packages = []
        for _ in range(51):
            package = self.name("p")
            self.release("heron", package, "1.0")
            self.release("heron", package, "2.0")
            self.advisory("heron", package, "1.0", "2.0")
            packages.append({"ecosystem": "heron", "package": package, "version": "1.0"})
        dep = self.deployment()
        self.scan(dep, packages)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(BASE + "/dashboard")
            page.get_by_test_id("dashboard-token").fill(TOKENS["ops"])
            page.get_by_test_id("dashboard-open").click()
            page.get_by_test_id("summary-day").wait_for(state="visible")
            self.assertEqual(50, page.get_by_test_id("exposures").locator(":scope > *").count())
            browser.close()

    def test_l14_dashboard_exploited_takes_precedence_over_overdue(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            self.fail("Playwright with Chromium is required for dashboard verification: " + str(error))
        _, dep, aid = self.fixture("heron", "1.0", "2.0")
        self.status(call("POST", f"/advisories/{aid}/exploited", "feed", {"day": 100}, self.name("k")), 200)
        rows = self.status(call("GET", "/exposures", "ops"), 200)
        row = next(r for r in rows.get("exposures", rows) if r["deployment_id"] == dep and r["advisory_id"] == aid)
        self.assertTrue(row["exploited"])
        self.assertTrue(row["overdue"])
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(BASE + "/dashboard")
            page.get_by_test_id("dashboard-token").fill(TOKENS["ops"])
            page.get_by_test_id("dashboard-open").click()
            page.get_by_test_id("summary-day").wait_for(state="visible")
            self.assertEqual("exploited", page.get_by_test_id(f"exposure-{dep}/{aid}-state").inner_text())
            browser.close()

    def test_l14_l15_l16_l17_browser_flow(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            self.fail("Playwright with Chromium is required for dashboard verification: " + str(error))
        package, dep, aid = self.fixture("heron", "1.0", "2.0")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            external = []
            page.on("request", lambda req: external.append(req.url)
                    if urllib.parse.urlparse(req.url).netloc != urllib.parse.urlparse(BASE).netloc else None)
            page.goto(BASE + "/dashboard")
            for testid in ("summary-day", "summary-open-exposures", "summary-overdue", "summary-exploited-open", "summary-risk", "exposures"):
                self.assertFalse(page.get_by_test_id(testid).is_visible(), testid)
            page.get_by_test_id("dashboard-token").fill("wrong")
            page.get_by_test_id("dashboard-open").click()
            error = page.get_by_test_id("dashboard-error")
            error.wait_for(state="visible")
            self.assertTrue(error.inner_text().strip())
            self.assertFalse(page.get_by_test_id("exposures").is_visible())
            page.get_by_test_id("dashboard-token").fill(TOKENS["ops"])
            page.get_by_test_id("dashboard-open").click()
            page.get_by_test_id("summary-day").wait_for(state="visible")
            self.assertFalse(error.is_visible())
            for testid in ("summary-day", "summary-open-exposures", "summary-overdue", "summary-exploited-open", "summary-risk"):
                self.assertRegex(page.get_by_test_id(testid).inner_text(), r"^\d+$")
            select = page.get_by_test_id("exposures-ecosystem")
            self.assertEqual(["", *ECOS], select.locator("option").evaluate_all("o => o.map(x => x.value)"))
            select.select_option("heron")
            row = f"exposure-{dep}/{aid}"
            page.get_by_test_id(row).wait_for(state="visible")
            self.assertEqual(f"heron {package}", page.get_by_test_id(row + "-package").inner_text())
            self.assertEqual("1.0", page.get_by_test_id(row + "-version").inner_text())
            self.assertRegex(page.get_by_test_id(row + "-due").inner_text(), r"^\d+$")
            self.assertEqual("open", page.get_by_test_id(row + "-state").inner_text())
            self.assertLessEqual(page.get_by_test_id("exposures").locator(":scope > *").count(), 50)
            page.get_by_test_id("dashboard-refresh").click()
            self.assertEqual("heron", select.input_value())
            self.assertEqual(TOKENS["ops"], page.get_by_test_id("dashboard-token").input_value())
            self.assertEqual([], external)
            browser.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
