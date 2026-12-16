#!/usr/bin/env python3
"""Print one seat's room tool results (the commands it ran) inside one time window.

usage: window.py <room> <seat> <time-prefix e.g. 21:1>
Walks `band room messages --json` pages with --cursor until it is past the window.
Read-only; lines naming keys, tokens or secrets are dropped.
"""
import json, re, subprocess, sys

room, seat, prefix = sys.argv[1], sys.argv[2], sys.argv[3]
SECRET = re.compile(r"key|token|secret|credential|bearer", re.I)


def page(cursor):
    cmd = ["band", "room", "messages", room, "--type", "tool_result", "--json"]
    if cursor:
        cmd += ["--cursor", cursor]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    return json.loads(out)


def first_list(d):
    for v in d.values():
        if isinstance(v, list):
            return v
    return []


cursor, shown = None, 0
for _ in range(40):
    try:
        data = page(cursor)
    except Exception as exc:  # report, do not hide, a failed read
        print(f"read failed: {exc}")
        break
    items = first_list(data) if isinstance(data, dict) else data
    stamps = []
    for it in items:
        raw = json.dumps(it, ensure_ascii=False)
        m = re.search(r"20\d\d-\d\d-\d\dT(\d\d:\d\d:\d\d)", raw)
        if m:
            stamps.append(m.group(1))
        if m and m.group(1).startswith(prefix) and seat in raw and not SECRET.search(raw):
            print(m.group(1), raw[:260])
            shown += 1
    nxt = next((v for k, v in data.items() if "cursor" in k and v), None) if isinstance(data, dict) else None
    if not nxt or (stamps and min(stamps) < prefix):
        break
    cursor = nxt
print(f"-- {shown} results; oldest read {min(stamps) if stamps else 'none'}")
