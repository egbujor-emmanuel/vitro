"""Black-box helpers for the Exposure stage-1 specification suite.

This module deliberately uses only the Python standard library and the documented
HTTP API.  It does not import or inspect the product.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE_URL = os.environ.get("EXPOSURE_BASE_URL", "http://127.0.0.1:18080").rstrip("/")
CONTAINER = os.environ.get("EXPOSURE_CONTAINER")
NO_BODY = object()


def covers(*items):
    def decorate(function):
        function.ledger_items = items
        return function
    return decorate


class APITest(unittest.TestCase):
    def setUp(self):
        self.key_counter = 0
        self.reset()

    def key(self, label="k"):
        self.key_counter += 1
        return f"{self.id()}-{label}-{self.key_counter}"

    def request(self, method, path, token=None, body=NO_BODY, key=None,
                raw=None, headers=None, timeout=1.0):
        request_headers = dict(headers or {})
        data = raw
        if body is not NO_BODY:
            data = json.dumps(body, separators=(",", ":")).encode()
            request_headers["Content-Type"] = "application/json"
        if token is not None:
            request_headers["Authorization"] = f"Bearer {token}"
        if key is not None:
            request_headers["Idempotency-Key"] = key
        req = urllib.request.Request(BASE_URL + path, data=data,
                                     headers=request_headers, method=method)
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                status = response.status
                payload = response.read()
        except urllib.error.HTTPError as error:
            status = error.code
            payload = error.read()
        elapsed = time.monotonic() - started
        if not payload:
            parsed = None
        else:
            try:
                parsed = json.loads(payload)
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed = payload
        return status, parsed, elapsed

    def assert_error(self, response, status, code):
        actual_status, body, _ = response
        self.assertEqual(status, actual_status, body)
        self.assertIsInstance(body, dict, body)
        self.assertEqual(set(body), {"error"}, body)
        self.assertEqual(set(body["error"]), {"code", "message"}, body)
        self.assertEqual(code, body["error"]["code"], body)
        self.assertIsInstance(body["error"]["message"], str, body)
        self.assertTrue(body["error"]["message"], body)

    def assert_status(self, response, status):
        self.assertEqual(status, response[0], response[1])
        return response[1]

    def reset(self, body=None, expected=204):
        if body is None:
            body = {
                "teams": [{"team_id": "t1", "token": "t1-secret"},
                          {"team_id": "t2", "token": "t2-secret"}],
                "deployments": [
                    {"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                     "windows": [0, 3]},
                    {"deployment_id": "d2", "team_id": "t2", "criticality": 2,
                     "windows": [1, 4]},
                ],
                "feed_token": "feed-secret", "scanner_token": "scan-secret",
                "ops_token": "ops-secret",
            }
        response = self.request("POST", "/_test/reset", body=body, timeout=10.0)
        self.assertEqual(expected, response[0], response[1])
        self.assertLessEqual(response[2], 10.0)
        return response

    def post(self, path, body, token, key=None, expected=None):
        response = self.request("POST", path, token=token, body=body,
                                key=self.key() if key is None else key)
        if expected is not None:
            self.assert_status(response, expected)
        return response

    def release(self, package="libz", version="1.0.0", day=0, key=None):
        return self.post("/releases", {"package": package, "version": version,
                                      "day": day}, "feed-secret", key, 201)

    def advisory(self, advisory_id="A1", package="libz", ranges=None,
                 severity=75, likelihood=120, day=0, key=None):
        if ranges is None:
            ranges = [{"introduced": "1.0.0", "fixed": "1.2.0"}]
        return self.post("/advisories", {
            "advisory_id": advisory_id, "package": package, "ranges": ranges,
            "severity": severity, "likelihood": likelihood, "day": day,
        }, "feed-secret", key, 201)

    def scan(self, deployment="d1", packages=None, day=1, key=None):
        if packages is None:
            packages = [{"package": "libz", "version": "1.0.0"}]
        return self.post(f"/deployments/{deployment}/scans",
                         {"day": day, "packages": packages}, "scan-secret", key, 200)

    def plan(self, day=7, slots=10, key=None):
        return self.post("/plans", {"day": day, "slots": slots},
                         "ops-secret", key, 201)

    def exposures(self, token="ops-secret", query=""):
        response = self.request("GET", "/exposures" + query, token=token)
        return self.assert_status(response, 200)

    def deployment(self, deployment="d1", token="ops-secret"):
        response = self.request("GET", f"/deployments/{deployment}", token=token)
        return self.assert_status(response, 200)["deployment"]

    def restart(self, abrupt=True):
        self.assertTrue(CONTAINER, "restart cases require verification/run.sh")
        if abrupt:
            subprocess.run(["docker", "kill", CONTAINER], check=True,
                           capture_output=True, text=True)
            subprocess.run(["docker", "start", CONTAINER], check=True,
                           capture_output=True, text=True)
        else:
            subprocess.run(["docker", "restart", CONTAINER], check=True,
                           capture_output=True, text=True)
        deadline = time.monotonic() + 60
        last_error = None
        while time.monotonic() < deadline:
            try:
                if self.request("GET", "/health", timeout=1.0)[0] == 200:
                    return
            except Exception as error:  # connection refused while the process starts
                last_error = error
        self.fail(f"service did not become healthy after restart: {last_error}")

    def concurrent(self, functions):
        with ThreadPoolExecutor(max_workers=50) as executor:
            return list(executor.map(lambda function: function(), functions))
