#!/usr/bin/env bash
# Prints "FINAL" once a seat has sent a FINAL REPORT into the live room after the stage opened.
. "$(dirname "$0")/current.sh"
[ -n "$ROOM" ] || exit 0
mkdir -p /workspaces/modeltest && cd /workspaces/modeltest && cp ~/.local/share/opencode/opencode.db* . 2>/dev/null || exit 0
ROOM=$ROOM SINCE_MS=$SINCE_MS python3 - <<'PY' 2>/dev/null
import sqlite3, json, os
room, since = os.environ["ROOM"], int(os.environ["SINCE_MS"])
c = sqlite3.connect("opencode.db")
for (d,) in c.execute("select data from part where time_created > ?", (since,)):
    p = json.loads(d)
    if p.get("type") != "tool": continue
    inp = json.dumps(p.get("state", {}).get("input", {}))
    if "FINAL REPORT" in inp and room in inp and ("send" in p.get("tool", "") or " send " in inp):
        print("FINAL"); raise SystemExit
PY
