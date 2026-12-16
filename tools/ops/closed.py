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


LAST_STAGE = 4
CURRENT_ENV = "/workspaces/band-work/ops/current.env"


def last_stage_live() -> bool:
    """True when the live stage is the last one, read from the file stage.sh writes, so an
    autopilot started before --final existed still waits for the FINAL REPORT."""
    try:
        with open(CURRENT_ENV, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("STAGE="):
                    return int(line.split("=", 1)[1].strip().strip('"')) >= LAST_STAGE
    except (OSError, ValueError):
        return False
    return False


def closed(found: list[tuple[str, str, str, str]], final: bool = False) -> bool:
    """final: the last stage, which closes only on the FINAL REPORT (PROTOCOL P2: the report
    covers every stage, so the factory must not stop before the coordinator posts it)."""
    closers = ("FINAL REPORT",) if final else ("STAGE CLOSED", "FINAL REPORT")
    accepted_at = [t for t, kind, who, body in found
                   if kind == "text" and who == "gate" and opening(body).startswith("ACCEPTED")]
    final_at = [t for t, kind, who, body in found
                if kind == "text" and who == "coordinator"
                and opening(body).startswith(closers)]
    return bool(accepted_at and final_at and max(final_at) > min(accepted_at))


if __name__ == "__main__":
    if closed(messages(sys.argv[1]), final="--final" in sys.argv[2:] or last_stage_live()):
        print("CLOSED")
        sys.exit(0)
    sys.exit(1)
