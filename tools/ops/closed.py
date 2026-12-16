"""Exit 0 (and print CLOSED) when the live stage's room holds the gate's ACCEPTED and then the
coordinator's STAGE CLOSED (PROTOCOL P2, the per-stage close) or FINAL REPORT; exit 1 otherwise.

Reads `band room messages <room>` (as the account owner). A message counts only by its sender and
its first words after any leading mentions, so a seat that merely mentions "FINAL REPORT" or
"ACCEPTED" in passing does not close the stage.
"""
from __future__ import annotations

import re
import subprocess
import sys

LINE = re.compile(r"^(\S+Z) \[(\w+)\] (.+?) \((Agent|User)\): (.*)$")
MENTION = re.compile(r"^(@\[\[[0-9a-f-]+\]\]|@\S+)\s*")


CURSOR = re.compile(r"next_cursor: (\S+)")
PAGES = 3  # 100 text messages a page, newest first; the stage's closing messages are near the top


def messages(room: str) -> list[tuple[str, str, str, str]]:
    found: list[tuple[str, str, str, str]] = []
    cursor: str | None = None
    for _ in range(PAGES):
        args = ["band", "room", "messages", room, "--type", "text"]
        if cursor:
            args += ["--cursor", cursor]
        out = subprocess.run(args, capture_output=True, text=True, check=False).stdout
        for line in out.splitlines():
            m = LINE.match(line)
            if m:
                found.append((m.group(1), m.group(2), m.group(3), m.group(5)))
        nxt = CURSOR.search(out)
        if not nxt:
            break
        cursor = nxt.group(1)
    return found


def opening(text: str) -> str:
    text = text.strip()
    while True:
        stripped = MENTION.sub("", text, count=1)
        if stripped == text:
            return text
        text = stripped.strip()


def closed(found: list[tuple[str, str, str, str]]) -> bool:
    accepted_at = [t for t, kind, who, body in found
                   if kind == "text" and who == "gate" and opening(body).startswith("ACCEPTED")]
    final_at = [t for t, kind, who, body in found
                if kind == "text" and who == "coordinator"
                and opening(body).startswith(("STAGE CLOSED", "FINAL REPORT"))]
    return bool(accepted_at and final_at and max(final_at) > min(accepted_at))


if __name__ == "__main__":
    if closed(messages(sys.argv[1])):
        print("CLOSED")
        sys.exit(0)
    sys.exit(1)
