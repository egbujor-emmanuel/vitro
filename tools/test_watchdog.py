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
