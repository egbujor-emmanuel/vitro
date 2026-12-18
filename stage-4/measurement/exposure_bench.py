#!/usr/bin/env python3
"""Independent Exposure stage-4 quarter-loss bench. Stdlib only."""
import argparse
import copy
import functools
import itertools
import json
import re
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path


def _plain_parts(value):
    return tuple(map(int, value.split(".")))


def _wren_parts(value):
    main, _, build = value.partition("+")
    core, dash, prerelease = main.partition("-")
    return _plain_parts(core), bool(dash), prerelease.split(".") if dash else []


def _compare_wren(a, b):
    ca, pa, ia = _wren_parts(a)
    cb, pb, ib = _wren_parts(b)
    if ca != cb:
        return (ca > cb) - (ca < cb)
    if pa != pb:
        return -1 if pa else 1
    for left, right in zip(ia, ib):
        ln, rn = left.isdigit(), right.isdigit()
        if ln and rn:
            if int(left) != int(right):
                return (int(left) > int(right)) - (int(left) < int(right))
        elif ln != rn:
            return 1 if ln else -1
        elif left != right:
            return (left > right) - (left < right)
    return (len(ia) > len(ib)) - (len(ia) < len(ib))


def _heron_parts(value):
    epoch, mark, rest = value.partition("!")
    if not mark:
        epoch, rest = "0", value
    match = re.fullmatch(r"(\d+(?:\.\d+){0,4})(?:(a|b|rc|\.post|\.dev)(\d+))?", rest)
    if not match:
        raise ValueError(value)
    release = tuple(map(int, match.group(1).split(".")))
    release += (0,) * (5 - len(release))
    ranks = {".dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, ".post": 5}
    return int(epoch), release, ranks[match.group(2)], int(match.group(3) or 0)


def _crane_runs(value):
    runs = re.findall(r"\D*|\d*", value)
    return [run for run in runs if run != ""]


def _compare_crane_part(a, b):
    ar, br = _crane_runs(a), _crane_runs(b)
    length = max(len(ar), len(br))
    for index in range(length):
        left = ar[index] if index < len(ar) else ""
        right = br[index] if index < len(br) else ""
        if left == right:
            continue
        ld, rd = left.isdigit(), right.isdigit()
        if ld or rd:
            li = int(left) if ld else 0
            ri = int(right) if rd else 0
            if li != ri:
                return (li > ri) - (li < ri)
        else:
            # Debian order: ~, end, letters, ., +; letters retain ASCII order.
            def chars(text):
                result = []
                for char in text:
                    rank = 0 if char == "~" else 1 if char.isalpha() else 2 if char == "." else 3
                    result.append((rank, char))
                return result
            lc, rc = chars(left), chars(right)
            for lchar, rchar in zip(lc, rc):
                if lchar != rchar:
                    return (lchar > rchar) - (lchar < rchar)
            if len(lc) != len(rc):
                extra = left if len(lc) > len(rc) else right
                longer_is_older = extra.startswith("~")
                if len(lc) > len(rc):
                    return -1 if longer_is_older else 1
                return 1 if longer_is_older else -1
    return 0


def compare_version(a, b, ecosystem="plain"):
    if a == b:
        return 0
    if ecosystem in ("plain", "wren"):
        if ecosystem == "wren":
            result = _compare_wren(a, b)
        else:
            pa, pb = _plain_parts(a), _plain_parts(b)
            result = (pa > pb) - (pa < pb)
    elif ecosystem == "heron":
        pa, pb = _heron_parts(a), _heron_parts(b)
        result = (pa > pb) - (pa < pb)
    elif ecosystem == "crane":
        ae, mark, ar = a.partition(":")
        be, bmark, br = b.partition(":")
        if not mark:
            ae, ar = "0", a
        if not bmark:
            be, br = "0", b
        if int(ae) != int(be):
            return (int(ae) > int(be)) - (int(ae) < int(be))
        au, amark, arev = ar.partition("-")
        bu, bmark, brev = br.partition("-")
        result = _compare_crane_part(au, bu)
        if not result:
            result = _compare_crane_part(arev if amark else "0", brev if bmark else "0")
    else:
        raise ValueError(ecosystem)
    return result


def newer(a, b, ecosystem):
    return compare_version(a, b, ecosystem) > 0


def same(a, b, ecosystem):
    return compare_version(a, b, ecosystem) == 0


def inside(value, item_range, ecosystem):
    return ((item_range["introduced"] is None or
             compare_version(value, item_range["introduced"], ecosystem) >= 0) and
            (item_range["fixed"] is None or
             compare_version(value, item_range["fixed"], ecosystem) < 0))


def fix_by(severity, opened=0):
    tier = 7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180
    return opened + tier


def initial_state(scenario):
    ecosystem = scenario.get("ecosystem", "plain")
    advisories = {a["advisory_id"]: copy.deepcopy(a) for a in scenario["advisories"]}
    deployments = {}
    for deployment in scenario["deployments"]:
        deployments[deployment["deployment_id"]] = {
            "criticality": deployment["criticality"], "windows": deployment["windows"],
            "packages": dict(deployment["packages"]),
        }
    requirements = {}
    for package, releases in scenario.get("requirements", {}).items():
        for release, reqs in releases.items():
            requirements[(package, release)] = reqs
    releases = {p: sorted(values, key=functools.cmp_to_key(lambda a, b: compare_version(a, b, ecosystem)))
                for p, values in scenario["releases"].items()}
    return {"deployments": deployments, "advisories": advisories,
            "ecosystem": ecosystem, "releases": releases, "requirements": requirements,
            "yanked": set(scenario.get("yanks", [])),
            "freezes": copy.deepcopy(scenario.get("freezes", [])),
            "acceptances": copy.deepcopy(scenario.get("acceptances", []))}


def exposed(state, dep_id, advisory_id):
    deployment = state["deployments"][dep_id]
    return exposed_packages(state, deployment["packages"], advisory_id)


def exposed_packages(state, packages, advisory_id):
    advisory = state["advisories"][advisory_id]
    if advisory["package"] not in packages:
        return False
    value = packages[advisory["package"]]
    return any(inside(value, item_range, state["ecosystem"]) for item_range in advisory["ranges"])


def exposures(state):
    return [(deployment, advisory) for deployment in sorted(state["deployments"])
            for advisory in sorted(state["advisories"]) if exposed(state, deployment, advisory)]


def is_accepted(state, dep_id, advisory_id, day):
    return any(a["deployment_id"] == dep_id and a["advisory_id"] == advisory_id and
               a["from"] <= day <= a["until"] for a in state["acceptances"])


def is_frozen(state, dep_id, day):
    return any(f["deployment_id"] == dep_id and f["from"] <= day <= f["until"]
               for f in state["freezes"])


def weight(state, dep_id, advisory_id, day):
    if is_accepted(state, dep_id, advisory_id, day):
        return 0
    deployment = state["deployments"][dep_id]
    advisory = state["advisories"][advisory_id]
    flag_day = advisory.get("exploited_day")
    since = advisory.get("exploited_since", flag_day)
    exploited = flag_day is not None and flag_day <= day and since <= day
    overdue = day > fix_by(advisory["severity"])
    return deployment["criticality"] * advisory["severity"] * (10 if exploited else 1) * (5 if overdue else 1)


def released_closing(state, dep_id, advisory_id):
    deployment = state["deployments"][dep_id]
    advisory = state["advisories"][advisory_id]
    old = deployment["packages"][advisory["package"]]
    return [value for value in state["releases"].get(advisory["package"], [])
            if newer(value, old, state["ecosystem"]) and value not in state["yanked"] and
            not any(inside(value, item_range, state["ecosystem"]) for item_range in advisory["ranges"])]


def requirements_for(state, package, release):
    return state["requirements"].get((package, release), [])


def requirement_holds(packages, requirement, ecosystem):
    package = requirement["package"]
    return package in packages and inside(packages[package], requirement["range"], ecosystem)


def compatible_upgrade(state, dep_id, upgrades):
    if dep_id not in state["deployments"]:
        return False
    packages = dict(state["deployments"][dep_id]["packages"])
    changes = {}
    for upgrade in upgrades:
        package = upgrade["package"]
        if package not in packages or package in changes:
            return False
        target = upgrade["version"]
        if (not newer(target, packages[package], state["ecosystem"]) or
                target not in state["releases"].get(package, []) or target in state["yanked"]):
            return False
        changes[package] = target
        packages[package] = target
    for package, target in changes.items():
        reqs = requirements_for(state, package, target)
        if not all(requirement_holds(packages, req, state["ecosystem"]) for req in reqs):
            return False
    for package, current in list(packages.items()):
        if package in changes:
            continue
        for req in requirements_for(state, package, current):
            if req["package"] in changes and not requirement_holds(packages, req, state["ecosystem"]):
                return False
    return True


def packages_after(state, dep_id, upgrades):
    packages = dict(state["deployments"][dep_id]["packages"])
    for upgrade in upgrades:
        packages[upgrade["package"]] = upgrade["version"]
    return packages


def deployment_upgrades(upgrades, dep_id):
    return [upgrade for upgrade in upgrades if upgrade["deployment_id"] == dep_id]


def slot_count(upgrades, ecosystem):
    if ecosystem == "plain":
        keys = {(u["deployment_id"], ecosystem, u["package"]) for u in upgrades}
    else:
        keys = {(ecosystem, u["package"], u["version"]) for u in upgrades}
    return len(keys)


def single_addition(state, dep_id, advisory_id, upgrades, slots=None):
    if any(u["package"] == state["advisories"][advisory_id]["package"]
           for u in deployment_upgrades(upgrades, dep_id)):
        return None
    existing = deployment_upgrades(upgrades, dep_id)
    package = state["advisories"][advisory_id]["package"]
    for target in released_closing(state, dep_id, advisory_id):
        addition = {"deployment_id": dep_id, "ecosystem": state["ecosystem"],
                    "package": package, "version": target}
        if ((slots is None or slot_count(upgrades + [addition], state["ecosystem"]) <= slots) and
                compatible_upgrade(state, dep_id, existing + [addition])):
            return addition
    return None


def closing_set(state, dep_id, advisory_id, upgrades, slots):
    existing = deployment_upgrades(upgrades, dep_id)
    used = {u["package"] for u in existing}
    target_package = state["advisories"][advisory_id]["package"]
    if target_package in used:
        return None
    available = sorted(p for p in state["deployments"][dep_id]["packages"] if p not in used)
    for size in range(1, len(available) + 1):
        for combo in itertools.combinations(available, size):
            if target_package not in combo:
                continue
            choices = []
            for package in combo:
                current = state["deployments"][dep_id]["packages"][package]
                choices.append([v for v in state["releases"].get(package, [])
                                if newer(v, current, state["ecosystem"]) and v not in state["yanked"]])
            if any(not values for values in choices):
                continue
            for targets in itertools.product(*choices):
                additions = [{"deployment_id": dep_id, "ecosystem": state["ecosystem"],
                              "package": package, "version": target}
                             for package, target in zip(combo, targets)]
                complete = existing + additions
                if (slot_count(upgrades + additions, state["ecosystem"]) > slots or
                        not compatible_upgrade(state, dep_id, complete)):
                    continue
                packages = packages_after(state, dep_id, complete)
                if not exposed_packages(state, packages, advisory_id):
                    return additions
    return None


def baseline_plan(state, day, slots):
    upgrades = []
    while True:
        ranked = []
        for dep_id, advisory_id in exposures(state):
            if is_accepted(state, dep_id, advisory_id, day) or is_frozen(state, dep_id, day):
                continue
            if day % 7 not in state["deployments"][dep_id]["windows"]:
                continue
            if not released_closing(state, dep_id, advisory_id):
                continue
            ranked.append((-weight(state, dep_id, advisory_id, day), dep_id, advisory_id))
        ranked.sort()
        added = False
        for _, dep_id, advisory_id in ranked:
            addition = single_addition(state, dep_id, advisory_id, upgrades, slots)
            if addition is not None:
                upgrades.append(addition)
                added = True
                break
        if added:
            continue
        for _, dep_id, advisory_id in ranked:
            additions = closing_set(state, dep_id, advisory_id, upgrades, slots)
            if additions is not None:
                upgrades.extend(additions)
                added = True
                break
        if not added:
            break
    return upgrades


def failed_upgrade(scenario, upgrade, day):
    return any(f["day"] == day and f["deployment_id"] == upgrade["deployment_id"] and
               f.get("package", upgrade["package"]) == upgrade["package"]
               for f in scenario.get("failed_upgrades", []))


def apply_plan(state, upgrades, scenario=None, day=None):
    for upgrade in upgrades:
        if scenario is not None and failed_upgrade(scenario, upgrade, day):
            continue
        state["deployments"][upgrade["deployment_id"]]["packages"][upgrade["package"]] = upgrade["version"]


def quarter_loss(state, day):
    return sum(weight(state, deployment, advisory, day) for deployment, advisory in exposures(state))


def no_plan_loss(scenario):
    state = initial_state(scenario)
    return sum(quarter_loss(state, day) for day in range(scenario["days"]))


def run_baseline(scenario):
    state = initial_state(scenario)
    losses = []
    for day in range(scenario["days"]):
        apply_plan(state, baseline_plan(state, day, scenario["slots"]), scenario, day)
        losses.append(quarter_loss(state, day))
    return sum(losses)


def full_knowledge_size(state, dep_id, slots):
    dep_exposures = [a for d, a in exposures(state)
                     if d == dep_id and not is_accepted(state, d, a, 0)]
    if not dep_exposures:
        return 0
    if is_frozen(state, dep_id, 0):
        return None
    available = sorted(state["deployments"][dep_id]["packages"])
    for size in range(1, min(slots, len(available)) + 1):
        for combo in itertools.combinations(available, size):
            choices = []
            for package in combo:
                current = state["deployments"][dep_id]["packages"][package]
                choices.append([v for v in state["releases"].get(package, [])
                                if newer(v, current, state["ecosystem"]) and v not in state["yanked"]])
            if any(not values for values in choices):
                continue
            for targets in itertools.product(*choices):
                upgrades = [{"deployment_id": dep_id, "ecosystem": state["ecosystem"],
                             "package": package, "version": target}
                            for package, target in zip(combo, targets)]
                if not compatible_upgrade(state, dep_id, upgrades):
                    continue
                packages = packages_after(state, dep_id, upgrades)
                if all(not exposed_packages(state, packages, advisory) for advisory in dep_exposures):
                    return size
    return None


def validate_scenario(scenario):
    assert 1 <= scenario["days"] <= 180
    assert scenario["slots"] >= 0
    assert scenario.get("ecosystem", "plain") in ("plain", "wren", "heron", "crane")
    state = initial_state(scenario)
    needed = 0
    for dep_id in sorted(state["deployments"]):
        assert 0 in state["deployments"][dep_id]["windows"] or not any(
            d == dep_id and not is_accepted(state, d, a, 0) for d, a in exposures(state))
        size = full_knowledge_size(state, dep_id, scenario["slots"])
        assert size is not None
        needed += size
    assert needed <= scenario["slots"]


def load_set(path):
    data = json.loads(Path(path).read_text())
    for scenario in data["scenarios"]:
        scenario.setdefault("days", data["days"])
        validate_scenario(scenario)
    return data["scenarios"]


def aggregate(rows):
    values = [row["loss"] for row in rows]
    return {"inputs": len(values), "mean": statistics.mean(values),
            "min": min(values), "max": max(values),
            "pstdev": statistics.pstdev(values), "total": sum(values)}


def baseline_command(paths, repeat):
    scenarios = [(scenario, path) for path in paths for scenario in load_set(path)]
    rows = []
    for scenario, path in scenarios:
        losses = [run_baseline(scenario) for _ in range(repeat)]
        rows.append({"name": scenario["name"], "set": str(path), "loss": statistics.mean(losses),
                     "min": min(losses), "max": max(losses), "bound": 0,
                     "no_plan_loss": no_plan_loss(scenario)})
    return {"policy": "stage-4-starting-policy", "repeat": repeat,
            "aggregate": aggregate(rows), "inputs": rows}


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
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        except Exception as error:
            status, raw = 0, str(error).encode()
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
    if (not isinstance(upgrades, list) or
            slot_count(upgrades, state["ecosystem"]) > scenario["slots"]):
        return "upgrade list missing or slots exceeded"
    used = set()
    for upgrade in upgrades:
        if not isinstance(upgrade, dict) or set(upgrade) != {"deployment_id", "ecosystem", "package", "version"}:
            return "malformed upgrade"
        dep_id, package = upgrade["deployment_id"], upgrade["package"]
        if upgrade["ecosystem"] != state["ecosystem"]:
            return "wrong ecosystem"
        if dep_id not in state["deployments"]:
            return "unknown deployment"
        deployment = state["deployments"][dep_id]
        if day % 7 not in deployment["windows"] or is_frozen(state, dep_id, day):
            return "window/freeze violation"
        if package not in deployment["packages"] or (dep_id, package) in used:
            return "not running or duplicate deployment/package"
        try:
            compare_version(upgrade["version"], upgrade["version"], state["ecosystem"])
        except Exception:
            return "bad version"
        used.add((dep_id, package))
    for dep_id in {upgrade["deployment_id"] for upgrade in upgrades}:
        if not compatible_upgrade(state, dep_id, deployment_upgrades(upgrades, dep_id)):
            return "requirement violation, yanked release, or invalid release upgrade"
    if slot_count(upgrades, state["ecosystem"]) < scenario["slots"]:
        for dep_id, advisory_id in exposures(state):
            if is_accepted(state, dep_id, advisory_id, day) or is_frozen(state, dep_id, day):
                continue
            if day % 7 not in state["deployments"][dep_id]["windows"]:
                continue
            if single_addition(state, dep_id, advisory_id, upgrades, scenario["slots"]) is not None:
                return "underfilled while an exposure-closing upgrade remains"
            if closing_set(state, dep_id, advisory_id, upgrades, scenario["slots"]) is not None:
                return "underfilled while an exposure-closing upgrade set remains"
    return None


def run_candidate(client, scenario, prefix):
    state = initial_state(scenario)
    teams = sorted({deployment["team_id"] for deployment in scenario["deployments"]})
    body = {"teams": [{"team_id": team, "token": "tok-" + team} for team in teams],
            "deployments": [{"deployment_id": d["deployment_id"], "team_id": d["team_id"],
                             "criticality": d["criticality"], "windows": d["windows"]}
                            for d in scenario["deployments"]],
            "feed_token": "feed", "scanner_token": "scanner", "ops_token": "ops"}
    status, _ = client.call("POST", "/_test/reset", body=body, timeout=10)
    if status != 204:
        return None, "reset failed", client
    for package, versions in scenario["releases"].items():
        for value in versions:
            status, _ = client.call("POST", "/releases", "feed",
                                    {"ecosystem": state["ecosystem"], "package": package,
                                     "version": value, "day": 0,
                                     "requires": scenario.get("requirements", {}).get(package, {}).get(value, [])},
                                    f"{prefix}-rel-{package}-{value}")
            if status != 201:
                return None, "release failed", client
    for advisory in scenario["advisories"]:
        payload = {key: advisory[key] for key in ("advisory_id", "package", "ranges", "severity", "likelihood")}
        payload["day"] = 0
        payload["ecosystem"] = state["ecosystem"]
        status, _ = client.call("POST", "/advisories", "feed", payload, f"{prefix}-adv-{advisory['advisory_id']}")
        if status != 201:
            return None, "advisory failed", client
    for dep_id, deployment in state["deployments"].items():
        packages = [{"ecosystem": state["ecosystem"], "package": package, "version": value}
                    for package, value in sorted(deployment["packages"].items())]
        status, _ = client.call("POST", f"/deployments/{dep_id}/scans", "scanner",
                                {"day": 0, "packages": packages}, f"{prefix}-scan-initial-{dep_id}")
        if status != 200:
            return None, "initial scan failed", client
    for index, acceptance in enumerate(scenario.get("acceptances", [])):
        payload = {"deployment_id": acceptance["deployment_id"], "advisory_id": acceptance["advisory_id"],
                   "day": acceptance.get("day", 0), "until": acceptance["until"]}
        status, _ = client.call("POST", "/acceptances", "ops", payload, f"{prefix}-accept-{index}")
        if status != 201:
            return None, "acceptance failed", client
    for index, value in enumerate(scenario.get("yanks", [])):
        matches = [package for package, values in scenario["releases"].items() if value in values]
        if len(matches) != 1:
            return None, "invalid yank input", client
        status, _ = client.call("POST", "/yanks", "feed",
                                {"ecosystem": state["ecosystem"], "package": matches[0],
                                 "version": value, "day": 0}, f"{prefix}-yank-{index}")
        if status != 200:
            return None, "yank failed", client
    for index, freeze in enumerate(scenario.get("freezes", [])):
        payload = {"deployment_id": freeze["deployment_id"], "from": freeze["from"],
                   "until": freeze["until"], "day": freeze.get("day", 0)}
        status, _ = client.call("POST", "/freezes", "ops", payload, f"{prefix}-freeze-{index}")
        if status != 201:
            return None, "freeze failed", client
    loss = 0
    for day in range(scenario["days"]):
        for advisory in scenario["advisories"]:
            if advisory.get("exploited_day") != day:
                continue
            payload = {"day": day}
            if "exploited_since" in advisory:
                payload["since"] = advisory["exploited_since"]
            status, _ = client.call("POST", f"/advisories/{advisory['advisory_id']}/exploited", "feed",
                                    payload, f"{prefix}-exp-{advisory['advisory_id']}")
            if status != 200:
                return None, "exploited failed", client
        status, response = client.call("POST", "/plans", "ops", {"day": day, "slots": scenario["slots"]},
                                       f"{prefix}-plan-{day}")
        if status != 201 or not isinstance(response, dict) or not isinstance(response.get("plan"), dict):
            return None, f"plan day {day} failed", client
        upgrades = response["plan"].get("upgrades")
        error = check_plan(state, scenario, day, upgrades)
        if error:
            return None, f"day {day}: {error}", client
        apply_plan(state, upgrades, scenario, day)
        loss += quarter_loss(state, day)
        by_deployment = {}
        for upgrade in upgrades:
            by_deployment.setdefault(upgrade["deployment_id"], []).append(upgrade)
        for dep_id, changes in sorted(by_deployment.items()):
            packages = packages_after(state, dep_id, [])
            payload = [{"ecosystem": state["ecosystem"], "package": package, "version": value}
                       for package, value in sorted(packages.items())]
            status, _ = client.call("POST", f"/deployments/{dep_id}/scans", "scanner",
                                    {"day": day, "packages": payload}, f"{prefix}-scan-{day}-{dep_id}")
            if status != 200:
                return None, f"post-plan scan day {day} failed", client
    return loss, None, client


def score_command(base_url, paths, repeat):
    scenarios = [(scenario, path) for path in paths for scenario in load_set(path)]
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
        rows[-1]["pstdev"] = statistics.pstdev(losses)
    baseline_total = sum(row["baseline"] for row in rows)
    candidate_total = sum(row["loss"] for row in rows)
    return {"repeat": repeat, "aggregate": aggregate(rows), "baseline_total": baseline_total,
            "candidate_total": candidate_total,
            "gap_closed": None if baseline_total == 0 else (baseline_total-candidate_total)/baseline_total,
            "rule_breaks": sum(len(row["rule_breaks"]) for row in rows),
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
        command = sub.add_parser(name)
        command.add_argument("--inputs", action="append", required=True)
        command.add_argument("--repeat", type=int, default=3)
        if name == "score":
            command.add_argument("--base-url", required=True)
    args = parser.parse_args()
    if args.command == "baseline":
        result = baseline_command(args.inputs, args.repeat)
    else:
        result = score_command(args.base_url, args.inputs, args.repeat)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
