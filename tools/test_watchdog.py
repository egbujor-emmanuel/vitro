"""Unit tests for the watchdog's log matching, built from rehearsal 3b's real log lines."""

from watchdog import REJECTED, TURN_ENDED, failed_seat, parse_time

ROOM = "48d477c9-f661-4e0b-aff2-2fbefb845dd9"
DAEMON_LINE = (
    "2026-12-14T19:35:50.573502Z  WARN jam_host::acp: ACP agent rejected a prompt; the turn "
    f"failed and the runtime keeps running session_id=default-{ROOM} chat_id={ROOM} "
    'err=Internal error: Service Unavailable: router policy class "default" queue'
)
COORDINATOR_END = f"2026-12-14T19:35:50.689371044Z activity turn_ended session default-{ROOM}"
VERIFIER_END = f"2026-12-14T19:36:02.846171312Z activity turn_ended session default-{ROOM}"


def test_parse_time_keeps_nanosecond_fraction() -> None:
    assert parse_time("2026-12-14T19:35:50.689371044Z") - parse_time(
        "2026-12-14T19:35:50Z"
    ) == __import__("pytest").approx(0.689371044)


def test_rejection_line_yields_time_and_room() -> None:
    match = REJECTED.match(DAEMON_LINE)
    assert match is not None
    assert match.group(2) == ROOM


def test_turn_end_line_yields_room() -> None:
    match = TURN_ENDED.match(COORDINATOR_END)
    assert match is not None
    assert match.group(2) == ROOM


def test_failed_seat_is_the_one_whose_turn_ended_just_after() -> None:
    at = parse_time(REJECTED.match(DAEMON_LINE).group(1))
    ends = {
        "coordinator": [parse_time(TURN_ENDED.match(COORDINATOR_END).group(1))],
        "verifier": [parse_time(TURN_ENDED.match(VERIFIER_END).group(1))],
    }
    assert failed_seat(at, ends) == "coordinator"


def test_clean_turn_resets_only_when_no_failure_ended_it() -> None:
    from watchdog import clean_turn_since

    failure = 1000.0
    assert clean_turn_since([1001.0], [failure], since=900.0) is False  # ended by the failure
    assert clean_turn_since([1500.0], [failure], since=900.0) is True  # a later clean turn
    assert clean_turn_since([1500.0], [failure], since=1600.0) is False  # before the last wake


def test_no_seat_when_no_turn_ended_in_window() -> None:
    at = parse_time("2026-12-14T19:30:00Z")
    ends = {"coordinator": [parse_time("2026-12-14T19:35:50.689Z")]}
    assert failed_seat(at, ends) is None



class _Stop(Exception):
    pass


def _drive(monkeypatch, failures, ends, start, stop):
    """Run main() from `start` to `stop` against logs that grow with the clock; return wakes."""
    import watchdog

    clock = {"now": start}
    woken: list[str] = []
    monkeypatch.setattr(
        watchdog, "rejections", lambda room: [t for t in failures if t <= clock["now"]]
    )
    monkeypatch.setattr(
        watchdog,
        "turn_ends",
        lambda owner, seat, room: [t for t in ends.get(seat, []) if t <= clock["now"]],
    )
    monkeypatch.setattr(watchdog, "wake", lambda room, owner, seat, log, n: woken.append(seat))
    monkeypatch.setattr(watchdog.time, "time", lambda: clock["now"])

    def sleep(seconds):
        clock["now"] += seconds
        if clock["now"] >= stop:
            raise _Stop

    monkeypatch.setattr(watchdog.time, "sleep", sleep)
    try:
        watchdog.main(ROOM, "owner", "unused.log", ["coordinator", "verifier"])
    except _Stop:
        pass
    return woken


FAILURE_0152 = parse_time("2026-12-15T01:52:23.833771Z")
END_0152 = parse_time("2026-12-15T01:52:23.960050854Z")  # the turn that failure ended


def test_clean_turn_before_the_failure_does_not_cancel_its_wake(monkeypatch) -> None:
    # Real case from run 3c: the coordinator finished a clean turn at 01:40, then a 503 at
    # 01:52:23 ended its next turn. The wake must still go out after the 60 s backoff.
    ends = {"coordinator": [parse_time("2026-12-15T01:40:00Z"), END_0152]}
    start = parse_time("2026-12-15T01:30:00Z")
    woken = _drive(monkeypatch, [FAILURE_0152], ends, start, FAILURE_0152 + 200)
    assert woken == ["coordinator"]


def test_clean_turn_after_the_failure_cancels_its_wake(monkeypatch) -> None:
    ends = {"coordinator": [END_0152, parse_time("2026-12-15T01:52:40Z")]}
    start = parse_time("2026-12-15T01:30:00Z")
    woken = _drive(monkeypatch, [FAILURE_0152], ends, start, FAILURE_0152 + 200)
    assert woken == []
