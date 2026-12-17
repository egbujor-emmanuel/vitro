#!/usr/bin/env python3
"""Sum OpenCode token use per model (and per session) from OpenCode's local storage.

usage: opencode_usage.py <opencode data dir> <since epoch ms> <until epoch ms> <out.json>

OpenCode keeps each assistant message as JSON with modelID, providerID, tokens and time.created,
either in a SQLite database or as files under storage/message. Both are read; nothing else
from a message (no prompt or reply text) is copied out.
"""
import json, pathlib, sqlite3, sys
from collections import defaultdict

root = pathlib.Path(sys.argv[1]); since = int(sys.argv[2]); until = int(sys.argv[3]); out = sys.argv[4]


def records():
    for db in root.rglob("*.db"):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            for (table,) in con.execute("select name from sqlite_master where type='table'"):
                cols = [c[1] for c in con.execute(f"pragma table_info('{table}')")]
                if "data" not in cols:
                    continue
                sid = "session_id" if "session_id" in cols else None
                q = f"select data{', ' + sid if sid else ''} from '{table}'"
                for row in con.execute(q):
                    yield row[0], (row[1] if sid else None)
        except sqlite3.Error as exc:
            print(f"skip {db}: {exc}", file=sys.stderr)
    for f in root.glob("storage/message/*/*.json"):
        yield f.read_text(encoding="utf-8", errors="replace"), f.parent.name


per_model = defaultdict(lambda: defaultdict(int)); per_session = defaultdict(lambda: defaultdict(int))
seen = set()
for raw, session in records():
    try:
        m = json.loads(raw)
    except (TypeError, ValueError):
        continue
    if not isinstance(m, dict) or m.get("role") != "assistant" or "tokens" not in m:
        continue
    key = m.get("id") or raw[:200]
    if key in seen:
        continue
    seen.add(key)
    created = (m.get("time") or {}).get("created") or 0
    if not since <= created <= until:
        continue
    t = m["tokens"] or {}; cache = t.get("cache") or {}
    model = f'{m.get("providerID", "?")}/{m.get("modelID", "?")}'
    sess = m.get("sessionID") or session or "?"
    for bucket in (per_model[model], per_session[(sess, model)]):
        bucket["messages"] += 1
        bucket["input"] += t.get("input", 0) or 0
        bucket["output"] += t.get("output", 0) or 0
        bucket["reasoning"] += t.get("reasoning", 0) or 0
        bucket["cache_read"] += cache.get("read", 0) or 0
        bucket["cache_write"] += cache.get("write", 0) or 0
        bucket["first_ms"] = min(bucket.get("first_ms", created), created)
        bucket["last_ms"] = max(bucket.get("last_ms", 0), created)

result = {
    "window_ms": [since, until],
    "per_model": per_model,
    "per_session": [{"session": s, "model": m, **v} for (s, m), v in sorted(per_session.items())],
}
pathlib.Path(out).write_text(json.dumps(result, indent=1, default=dict))
for model, v in sorted(per_model.items()):
    print(model, dict(v))
