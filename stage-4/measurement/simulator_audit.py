#!/usr/bin/env python3
"""Run the supplied stage-4 world at its default size and audit every profile."""
import argparse
import json
import sys
import time
from pathlib import Path

TEST = Path("/workspaces/starfield-buildathon-2026/challenges/exposure/test")
sys.path.insert(0, str(TEST))
import world_4  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--profiles", nargs="+", default=list(world_4.PROFILES))
    args = parser.parse_args()
    rows = []
    for profile in args.profiles:
        quarter = world_4.make_quarter(args.seed, profile=profile)
        http = world_4.Http(args.base_url)
        started = time.monotonic()
        row = {"profile": profile, "deployments": 200, "advisories": 400, "days": 90}
        try:
            world = world_4.World(quarter, http, 4)
            result = world.play()
            world_4.audit(world)
            row.update(status="OK", loss=result.loss, completed_days=result.days)
        except Exception as error:  # WorldError is a total-loss rule break; retain its evidence.
            row.update(status="FAIL", error=f"{type(error).__name__}: {error}", loss=None)
        row.update(calls=http.calls, slowest_seconds=http.slowest,
                   wall_seconds=time.monotonic() - started)
        http.close()
        rows.append(row)
        print(json.dumps(row, sort_keys=True), flush=True)
    print(json.dumps({"seed": args.seed, "profiles": rows}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
