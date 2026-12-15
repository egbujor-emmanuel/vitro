"""Report a Claude Code seat session whose latest turn ended on a usage or rate limit."""
import json
import pathlib
import time

RECENT_SECONDS = 6 * 3600
for f in (pathlib.Path.home() / ".claude/projects").glob("*/*.jsonl"):
    if time.time() - f.stat().st_mtime > RECENT_SECONDS:
        continue
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines()[-3:]:
        if "hit your" in line and "limit" in line:
            stamp = json.loads(line).get("timestamp", "")[11:19]
            print("LIMIT claude-session", f.name[:8], stamp)
            break
