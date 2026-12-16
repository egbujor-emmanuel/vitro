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

Every wake is appended to the wake log. A seat is never abandoned: after the backoff list runs
out it is woken every BACKOFF_SECONDS[-1] seconds until a turn ends cleanly.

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
# Short first waits: most provider refusals (queue full, overloaded, one 429) clear within
# seconds, and every minute a seat waits is a minute the stage stands still.
BACKOFF_SECONDS = (20, 45, 90, 180) + (300,) * 8
MAX_WAKES = len(BACKOFF_SECONDS)  # shown in the wake log; the cap no longer stops wakes
WAKE_SPACING_SECONDS = 20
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


def clean_turn_since(
    ends: list[float], failures: list[float], since: float
) -> bool:
    """True when the seat finished a turn after `since` that no provider failure ended."""
    return any(
        end > since and not any(0.0 <= end - at <= MATCH_WINDOW_SECONDS for at in failures)
        for end in ends
    )


def main(room: str, owner: str, wake_log: str, seats: list[str]) -> None:
    # Failures logged before this watchdog started belong to earlier turns: never wake for them.
    handled: set[float] = set(rejections(room))
    # Consecutive failures per seat: a turn that ends cleanly resets the count, so a long
    # stage with an occasional rate limit never runs out of wakes; a seat that fails
    # MAX_WAKES times in a row keeps being woken at the longest backoff.
    streak: dict[str, int] = {seat: 0 for seat in seats}
    # Time of each seat's latest provider failure: only a clean turn after it counts as recovery.
    last_failure: dict[str, float] = {seat: time.time() for seat in seats}
    due: list[tuple[float, str]] = []
    next_slot = 0.0
    while True:
        failures = rejections(room)
        ends = {seat: turn_ends(owner, seat, room) for seat in seats}
        for seat in seats:
            if streak[seat] and clean_turn_since(ends[seat], failures, last_failure[seat]):
                # The seat recovered on its own (another message woke it): drop its queued wake.
                streak[seat] = 0
                due = [d for d in due if d[1] != seat]
        for at in failures:
            if at in handled:
                continue
            seat = failed_seat(at, ends)
            if seat is None:
                continue  # turn end not logged yet; look again next poll
            handled.add(at)
            last_failure[seat] = max(last_failure[seat], at)
            if all(s != seat for _, s in due):
                wait = BACKOFF_SECONDS[min(streak[seat], len(BACKOFF_SECONDS) - 1)]
                due.append((time.time() + wait, seat))
                streak[seat] += 1
        now = time.time()
        for when, seat in sorted(d for d in due if d[0] <= now):
            if now < next_slot:
                break  # space wakes apart so they do not hit the provider together
            due.remove((when, seat))
            wake(room, owner, seat, wake_log, streak[seat])
            next_slot = now + WAKE_SPACING_SECONDS
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    if len(sys.argv) < 5:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:])
