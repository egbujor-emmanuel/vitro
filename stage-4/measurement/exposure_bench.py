#!/usr/bin/env python3
"""Independent Exposure stage-1 quarter-loss bench. Stdlib only."""
import argparse
import copy
import json
import math
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path


def version(value):
    return tuple(map(int, value.split(".")))


def inside(v, r):
    return ((r["introduced"] is None or v >= version(r["introduced"])) and
            (r["fixed"] is None or v < version(r["fixed"])))


def fix_by(severity, opened=0):
    tier = 7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180
    return opened + tier


def initial_state(scenario):
    advisories = {a["advisory_id"]: a for a in scenario["advisories"]}
    deployments = {}
    for d in scenario["deployments"]:
        deployments[d["deployment_id"]] = {
            "criticality": d["criticality"], "windows": d["windows"],
            "packages": dict(d["packages"]),
        }
    return {"deployments": deployments, "advisories": advisories,
            "releases": {p: sorted(map(version, vs)) for p, vs in scenario["releases"].items()}}


def exposed(state, dep_id, advisory_id):
    d = state["deployments"][dep_id]
    a = state["advisories"][advisory_id]
    if a["package"] not in d["packages"]:
        return False
    v = version(d["packages"][a["package"]])
    return any(inside(v, r) for r in a["ranges"])


def exposures(state):
    return [(d, a) for d in sorted(state["deployments"])
            for a in sorted(state["advisories"]) if exposed(state, d, a)]


def weight(state, dep_id, advisory_id, day):
    d = state["deployments"][dep_id]
    a = state["advisories"][advisory_id]
    exploited = a.get("exploited_day") is not None and a["exploited_day"] <= day
    overdue = day > fix_by(a["severity"])
    return d["criticality"] * a["severity"] * (10 if exploited else 1) * (5 if overdue else 1)


def released_closing(state, dep_id, advisory_id):
    d = state["deployments"][dep_id]
    a = state["advisories"][advisory_id]
    old = version(d["packages"][a["package"]])
    return [v for v in state["releases"].get(a["package"], [])
            if v > old and not any(inside(v, r) for r in a["ranges"])]


def baseline_plan(state, day, slots):
    ranked = []
    for dep_id, advisory_id in exposures(state):
        d = state["deployments"][dep_id]
        if day % 7 not in d["windows"] or not released_closing(state, dep_id, advisory_id):
            continue
        ranked.append((-weight(state, dep_id, advisory_id, day), dep_id, advisory_id))
    upgrades = []
    used = set()
    for _, dep_id, advisory_id in sorted(ranked):
        package = state["advisories"][advisory_id]["package"]
        if (dep_id, package) in used:
            continue
        target = min(released_closing(state, dep_id, advisory_id))
        upgrades.append({"deployment_id": dep_id, "package": package,
                         "version": ".".join(map(str, target))})
        used.add((dep_id, package))
        if len(upgrades) == slots:
            break
    return upgrades


def apply_plan(state, upgrades):
    for u in upgrades:
        state["deployments"][u["deployment_id"]]["packages"][u["package"]] = u["version"]


def quarter_loss(state, day):
    return sum(weight(state, d, a, day) for d, a in exposures(state))


def no_plan_loss(scenario):
    state = initial_state(scenario)
    return sum(quarter_loss(state, day) for day in range(scenario["days"]))


def run_baseline(scenario):
    state = initial_state(scenario)
    losses = []
    for day in range(scenario["days"]):
        apply_plan(state, baseline_plan(state, day, scenario["slots"]))
        losses.append(quarter_loss(state, day))
    return sum(losses)


def validate_scenario(scenario):
    assert scenario["days"] == 90
    assert scenario["slots"] >= 0
    # Every bench input has a full-knowledge zero-loss plan on day zero.
    state = initial_state(scenario)
    needed = set()
    for dep_id, advisory_id in exposures(state):
        assert advisory_id in state["advisories"]
        assert released_closing(state, dep_id, advisory_id)
        assert 0 in state["deployments"][dep_id]["windows"]
        needed.add((dep_id, state["advisories"][advisory_id]["package"]))
    assert len(needed) <= scenario["slots"]
    # One newest release per deployment/package closes every initial exposure.
    for dep_id, package in needed:
        candidates = state["releases"][package]
        state["deployments"][dep_id]["packages"][package] = ".".join(map(str, max(candidates)))
    assert not exposures(state)


def load_set(path):
    data = json.loads(Path(path).read_text())
    for scenario in data["scenarios"]:
        scenario.setdefault("days", data["days"])
        validate_scenario(scenario)
    return data["scenarios"]


def aggregate(rows):
    values = [r["loss"] for r in rows]
    return {"inputs": len(values), "mean": statistics.mean(values),
            "min": min(values), "max": max(values),
            "pstdev": statistics.pstdev(values), "total": sum(values)}


def baseline_command(paths, repeat):
    scenarios = [(s, p) for p in paths for s in load_set(p)]
    rows = []
    for s, path in scenarios:
        losses = [run_baseline(s) for _ in range(repeat)]
        rows.append({"name": s["name"], "set": str(path), "loss": statistics.mean(losses),
                     "min": min(losses), "max": max(losses), "bound": 0,
                     "no_plan_loss": no_plan_loss(s)})
    return {"policy": "section-14", "repeat": repeat, "aggregate": aggregate(rows), "inputs": rows}


class Client:
    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")
        self.slowest = 0.0
        self.late = []

    def call(self, method, path, token=None, body=None, key=None, timeout=1.0):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        if key:
            headers["Idempotency-Key"] = key
        data = None if body is None else json.dumps(body, separators=(",", ":")).encode()
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except Exception as e:
            status, raw = 0, str(e).encode()
        elapsed = time.monotonic() - started
        self.slowest = max(self.slowest, elapsed)
        if elapsed > timeout:
            self.late.append({"path": path, "seconds": elapsed, "limit": timeout})
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = None
        return status, parsed


def check_plan(state, scenario, day, upgrades):
    if not isinstance(upgrades, list) or len(upgrades) > scenario["slots"]:
        return "upgrade list missing or slots exceeded"
    used = set()
    for u in upgrades:
        if not isinstance(u, dict) or set(u) != {"deployment_id", "package", "version"}:
            return "malformed upgrade"
        dep_id, package = u["deployment_id"], u["package"]
        if dep_id not in state["deployments"]:
            return "unknown deployment"
        d = state["deployments"][dep_id]
        if day % 7 not in d["windows"]:
            return "window violation"
        if package not in d["packages"] or (dep_id, package) in used:
            return "not running or duplicate deployment/package"
        try:
            target = version(u["version"])
        except Exception:
            return "bad version"
        if target <= version(d["packages"][package]) or target not in state["releases"].get(package, []):
            return "not a newer release"
        used.add((dep_id, package))
    if len(upgrades) < scenario["slots"]:
        for dep_id, advisory_id in exposures(state):
            package = state["advisories"][advisory_id]["package"]
            if (dep_id, package) in used or day % 7 not in state["deployments"][dep_id]["windows"]:
                continue
            if released_closing(state, dep_id, advisory_id):
                return "underfilled while an exposure-closing upgrade remains"
    return None


def run_candidate(client, scenario, prefix):
    state = initial_state(scenario)
    teams = sorted({d["team_id"] for d in scenario["deployments"]})
    body = {"teams": [{"team_id": t, "token": "tok-" + t} for t in teams],
            "deployments": [{"deployment_id": d["deployment_id"], "team_id": d["team_id"],
                             "criticality": d["criticality"], "windows": d["windows"]}
                            for d in scenario["deployments"]],
            "feed_token": "feed", "scanner_token": "scanner", "ops_token": "ops"}
    status, _ = client.call("POST", "/_test/reset", body=body, timeout=10)
    if status != 204:
        return None, "reset failed", client
    for package, versions in scenario["releases"].items():
        for v in versions:
            status, _ = client.call("POST", "/releases", "feed",
                                    {"package": package, "version": v, "day": 0},
                                    f"{prefix}-rel-{package}-{v}")
            if status != 201:
                return None, "release failed", client
    for a in scenario["advisories"]:
        payload = {k: a[k] for k in ("advisory_id", "package", "ranges", "severity", "likelihood")}
        payload["day"] = 0
        status, _ = client.call("POST", "/advisories", "feed", payload, f"{prefix}-adv-{a['advisory_id']}")
        if status != 201:
            return None, "advisory failed", client
        if a.get("exploited_day") is not None:
            status, _ = client.call("POST", f"/advisories/{a['advisory_id']}/exploited", "feed",
                                    {"day": a["exploited_day"]}, f"{prefix}-exp-{a['advisory_id']}")
            if status != 200:
                return None, "exploited failed", client
    for dep_id, d in state["deployments"].items():
        packages = [{"package": p, "version": v} for p, v in sorted(d["packages"].items())]
        status, _ = client.call("POST", f"/deployments/{dep_id}/scans", "scanner",
                                {"day": 0, "packages": packages}, f"{prefix}-scan-initial-{dep_id}")
        if status != 200:
            return None, "initial scan failed", client
    loss = 0
    for day in range(scenario["days"]):
        status, response = client.call("POST", "/plans", "ops", {"day": day, "slots": scenario["slots"]},
                                       f"{prefix}-plan-{day}")
        if status != 201 or not isinstance(response, dict) or not isinstance(response.get("plan"), dict):
            return None, f"plan day {day} failed", client
        upgrades = response["plan"].get("upgrades")
        error = check_plan(state, scenario, day, upgrades)
        if error:
            return None, f"day {day}: {error}", client
        apply_plan(state, upgrades)
        loss += quarter_loss(state, day)
        by_deployment = {}
        for u in upgrades:
            by_deployment.setdefault(u["deployment_id"], []).append(u)
        for dep_id, changes in sorted(by_deployment.items()):
            packages = dict(state["deployments"][dep_id]["packages"])
            for u in changes:
                packages[u["package"]] = u["version"]
            payload = [{"package": p, "version": v} for p, v in sorted(packages.items())]
            status, _ = client.call("POST", f"/deployments/{dep_id}/scans", "scanner",
                                    {"day": day, "packages": payload}, f"{prefix}-scan-{day}-{dep_id}")
            if status != 200:
                return None, f"post-plan scan day {day} failed", client
    return loss, None, client


def score_command(base_url, paths, repeat):
    scenarios = [(s, p) for p in paths for s in load_set(p)]
    rows = []
    slowest = 0.0
    late = []
    for index, (scenario, path) in enumerate(scenarios):
        losses, breaks = [], []
        for repetition in range(repeat):
            client = Client(base_url)
            loss, error, client = run_candidate(client, scenario, f"m{index}-{repetition}-{int(time.time()*1000)}")
            slowest = max(slowest, client.slowest)
            late.extend(client.late)
            if error or client.late:
                breaks.append(error or "late response")
                losses.append(no_plan_loss(scenario))
            else:
                losses.append(loss)
        baseline = run_baseline(scenario)
        candidate = statistics.mean(losses)
        rows.append({"name": scenario["name"], "set": str(path), "baseline": baseline,
                     "loss": candidate, "min": min(losses), "max": max(losses),
                     "bound": 0, "rule_breaks": breaks})
    b = sum(r["baseline"] for r in rows)
    c = sum(r["loss"] for r in rows)
    return {"repeat": repeat, "aggregate": aggregate(rows), "baseline_total": b,
            "candidate_total": c, "gap_closed": None if b == 0 else (b-c)/b,
            "rule_breaks": sum(len(r["rule_breaks"]) for r in rows),
            "late_responses": len(late), "slowest_seconds": slowest, "inputs": rows}


def public_view(result):
    result = copy.deepcopy(result)
    for row in result["inputs"]:
        row.pop("set", None)
        row.pop("no_plan_loss", None)
    return result


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("baseline", "score"):
        p = sub.add_parser(name)
        p.add_argument("--inputs", action="append", required=True)
        p.add_argument("--repeat", type=int, default=3)
        if name == "score":
            p.add_argument("--base-url", required=True)
    args = parser.parse_args()
    if args.command == "baseline":
        result = baseline_command(args.inputs, args.repeat)
    else:
        result = score_command(args.base_url, args.inputs, args.repeat)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
