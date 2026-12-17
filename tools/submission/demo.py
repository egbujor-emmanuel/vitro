"""Fill a running stage service with a short quarter from the kit's own simulator, so the
dashboard has real data to show, then print the ops token to open it with.

Usage: python demo.py <kit>/challenges/exposure/test <stage 1-4> [base url] [days]
"""

from __future__ import annotations

import importlib
import sys

DEFAULT_URL = "http://127.0.0.1:8080"
DEFAULT_DAYS = 30
SEED = 7


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    test_dir, stage = sys.argv[1], int(sys.argv[2])
    url = sys.argv[3] if len(sys.argv) > 3 else DEFAULT_URL
    days = int(sys.argv[4]) if len(sys.argv) > 4 else DEFAULT_DAYS
    sys.path.insert(0, test_dir)
    world = importlib.import_module(f"world_{stage}")
    quarter = world.make_quarter(SEED, days=days, deployments=60)
    played = world.World(quarter, world.Http(url), stage)
    result = played.play()
    world.audit(played)
    print(f"played {days} days of quarter {SEED} against stage {stage}: loss {result.loss}, "
          f"audit clean")
    print(f"open {url}/dashboard and paste this ops token: {quarter['reset']['ops_token']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
