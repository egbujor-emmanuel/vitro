"""Wake a seat whose turn failed on a model-provider error.

A seat takes a turn only when a message mentions it. When the provider rejects a
request (for example NVIDIA's free tier answering 503 after 15 s in its queue), the
seat's turn ends and nothing would ever wake it, so one dropped request stalls the
band. This watchdog runs on the factory machine with no model behind it:

1. It reads the BAND daemon log for "ACP agent rejected a prompt; the turn failed"
   in the watched room.
2. It finds the seat whose turn ended within a few seconds of that line.
3. After a backoff it posts one fixed message, from its own `watchdog` identity,
   mentioning that seat: RESUME_TEXT below. The text carries no task content.

Every wake is appended to the wake log. A seat is woken at most MAX_WAKES times.

Usage: python3 tools/watchdog.py <room-id> <owner> <wake-log> [seat ...]
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from datetime import datetime, timezone

DAEMON_LOG = "/tmp/jamd.log"
POLL_SECONDS = 20
MATCH_WINDOW_SECONDS = 3.0
BACKOFF_SECONDS = (60, 120, 240, 480, 900, 900)
MAX_WAKES = len(BACKOFF_SECONDS)
RESUME_TEXT = (
    "RESUME (automatic, from the factory watchdog): your previous turn ended because the "
    "model provider rejected a request. Continue from the room's current state."
)
REJECTED = re.compile(
    r"^(\S+)\s+WARN .*ACP agent rejected a prompt; the turn failed.*chat_id=(\S+)"
)
TURN_ENDED = re.compile(r"^(\S+) activity turn_ended session default-(\S+)")


def parse_time(stamp: str) -> float:
    """Parse an RFC 3339 stamp with up to nanosecond digits into epoch seconds."""
    head, _, frac = stamp.rstrip("Z").partition(".")
    seconds = datetime.strptime(head, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return seconds.timestamp() + (float("0." + frac) if frac else 0.0)


def rejections(room: str) -> list[float]:
    try:
        with open(DAEMON_LOG, encoding="utf-8", errors="replace") as log:
            return [
                parse_time(m.group(1))
                for m in (REJECTED.match(line) for line in log)
                if m and m.group(2) == room
            ]
    except FileNotFoundError:
        return []


def turn_ends(owner: str, seat: str, room: str) -> list[float]:
    out = subprocess.run(
        ["band", "logs", "--as", f"{owner}/{seat}"],
        capture_output=True, text=True, check=False,
    ).stdout
    return [
        parse_time(m.group(1))
        for m in (TURN_ENDED.match(line) for line in out.splitlines())
        if m and m.group(2) == room
    ]


def failed_seat(at: float, ends: dict[str, list[float]]) -> str | None:
    for seat, times in ends.items():
        if any(0.0 <= t - at <= MATCH_WINDOW_SECONDS for t in times):
            return seat
    return None


def wake(room: str, owner: str, seat: str, wake_log: str, count: int) -> None:
    text = f"@{owner}/{seat} {RESUME_TEXT}"
    result = subprocess.run(
        ["band", "send", room, text, "--as", f"{owner}/watchdog"],
        capture_output=True, text=True, check=False,
    )
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    status = (result.stdout or result.stderr).strip().replace("\n", " ")
    with open(wake_log, "a", encoding="utf-8") as log:
        log.write(f"{stamp} wake {count}/{MAX_WAKES} {seat}: {status}\n")


def main(room: str, owner: str, wake_log: str, seats: list[str]) -> None:
    # Failures logged before this watchdog started belong to earlier turns: never wake for them.
    handled: set[float] = set(rejections(room))
    wakes: dict[str, int] = {seat: 0 for seat in seats}
    due: list[tuple[float, str]] = []
    while True:
        ends = {seat: turn_ends(owner, seat, room) for seat in seats}
        for at in rejections(room):
            if at in handled:
                continue
            seat = failed_seat(at, ends)
            if seat is None:
                continue  # turn end not logged yet; look again next poll
            handled.add(at)
            if wakes[seat] < MAX_WAKES:
                due.append((time.time() + BACKOFF_SECONDS[wakes[seat]], seat))
                wakes[seat] += 1
        now = time.time()
        for when, seat in [d for d in due if d[0] <= now]:
            due.remove((when, seat))
            wake(room, owner, seat, wake_log, wakes[seat])
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    if len(sys.argv) < 5:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:])
