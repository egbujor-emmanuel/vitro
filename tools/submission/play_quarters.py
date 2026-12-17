"""Play the kit's own sample quarters against a running stage service and audit each one.

The judges' Exposure score comes from held quarters that are not in the kit, so this does
not compute it. It shows what decides whether a quarter scores at all: the quarter plays to
the end with no rule broken, no answer after the 1-second limit, and no report that differs
from what the simulator sent (`world_N.audit`). It prints each quarter's loss and wall time.

Usage: python play_quarters.py <kit test dir> <stage> <base url> <seed> [<seed> ...]
"""

from __future__ import annotations

import importlib
import inspect
import json
import sys
import time


def main() -> int:
    test_dir, stage, url, seeds = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4:]
    sys.path.insert(0, test_dir)
    world = importlib.import_module(f"world_{stage}")
    profiles = getattr(world, "PROFILES", ("standard",))
    takes_profile = "profile" in inspect.signature(world.make_quarter).parameters
    rows, failed = [], 0
    for seed in seeds:
        for profile in profiles if takes_profile else ("standard",):
            kwargs = {"profile": profile} if takes_profile else {}
            quarter = world.make_quarter(int(seed), **kwargs)
            started = time.monotonic()
            row = {"stage": stage, "seed": int(seed), "profile": profile}
            try:
                played = world.World(quarter, world.Http(url), stage)
                row["loss"] = played.play().loss
                world.audit(played)
                row["audit"] = "clean"
            except Exception as error:  # a WorldError names the broken rule; report it
                failed += 1
                row["audit"] = f"{type(error).__name__}: {str(error)[:300]}"
            row["seconds"] = round(time.monotonic() - started, 1)
            rows.append(row)
            print(json.dumps(row), flush=True)
    print(f"stage {stage}: {len(rows) - failed}/{len(rows)} quarters played clean")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
