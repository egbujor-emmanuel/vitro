"""Diagnose a stage service against the kit's simulator: full error text, and the time of
every request with the 1-second limit lifted, so a slow endpoint shows how slow it is.

Usage: python diagnose.py <kit test dir> <stage> <base url> <seed> <profile> [days]
"""

from __future__ import annotations

import collections
import importlib
import sys
import time
import traceback


def main() -> int:
    test_dir, stage, url, seed, profile = sys.argv[1:6]
    days = int(sys.argv[6]) if len(sys.argv) > 6 else 90
    sys.path.insert(0, test_dir)
    world_1 = importlib.import_module("world_1")
    world = importlib.import_module(f"world_{stage}")
    times: dict[str, list[float]] = collections.defaultdict(list)
    original = world_1.Http._timed

    def timed(self, method, path, **kwargs):
        started = time.monotonic()
        try:
            return original(self, method, path, **kwargs)
        finally:
            times[f"{method} {path.split('?')[0]}"].append(time.monotonic() - started)

    world_1.Http._timed = timed
    kwargs = {"profile": profile} if stage in ("3", "4") else {}
    quarter = world.make_quarter(int(seed), days=days, **kwargs)
    played = world.World(quarter, world.Http(url, limit=120), int(stage))
    try:
        result = played.play()
        world.audit(played)
        print(f"CLEAN loss={result.loss}")
    except Exception:  # print the whole error: it names the rule or the record that differs
        print("ERROR on day", getattr(played, "day", "?"))
        print(traceback.format_exc()[-6000:])
    for name, values in sorted(times.items(), key=lambda kv: -max(kv[1]))[:8]:
        values.sort()
        print(f"{name:32s} n={len(values):5d} median={values[len(values) // 2] * 1000:8.1f} ms "
              f"max={values[-1] * 1000:9.1f} ms over_1s={sum(v > 1 for v in values)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
