#!/usr/bin/env python3
"""Export one room's full history (every message type) with the BAND CLI, oldest first.

usage: rooms.py <room id> <out.json>
Pages `band room messages <room> --json --cursor ...` until Band returns no next cursor.
Objects are written exactly as Band returned them; only their order is made chronological.
"""
import json, subprocess, sys

room, out = sys.argv[1], sys.argv[2]


def page(cursor):
    cmd = ["band", "room", "messages", room, "--json"] + (["--cursor", cursor] if cursor else [])
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if res.returncode != 0:
        raise SystemExit(f"band failed: {res.stderr[:300]}")
    return json.loads(res.stdout)


items, cursor, pages, seen = [], None, 0, set()
while True:
    data = page(cursor); pages += 1
    batch = next((v for v in data.values() if isinstance(v, list)), []) if isinstance(data, dict) else data
    new = [m for m in batch if m.get("id") not in seen]
    seen.update(m.get("id") for m in new); items.extend(new)
    nxt = next((v for k, v in data.items() if "cursor" in k.lower() and v), None) if isinstance(data, dict) else None
    if not nxt or not new or pages > 2000:
        break
    cursor = nxt

def stamp(m):
    return m.get("insertedAt") or m.get("inserted_at") or m.get("createdAt") or m.get("created_at") or ""

items.sort(key=stamp)
json.dump(items, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
types = {}
for m in items:
    t = m.get("messageType") or m.get("message_type") or "?"; types[t] = types.get(t, 0) + 1
print(f"{room}: {len(items)} messages in {pages} pages; keys {sorted(items[0].keys()) if items else []}")
print("  types", types)
for m in (items[:1] + items[-3:]):
    who = m.get("senderName") or m.get("sender_name") or "?"
    text = str(m.get("content", ""))[:110].replace("\n", " ")
    print("  ", stamp(m), who, "|", text)
