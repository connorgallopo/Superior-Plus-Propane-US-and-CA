"""When the next reading is expected, from when earlier ones appeared."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.superior_plus_propane.cadence import (
    appearance_time,
    delay_until_next_poll,
    estimate_cadence,
)

START = datetime(2026, 12, 1, 6, tzinfo=UTC)
HOUR = timedelta(hours=1)


def daily(count: int) -> list[datetime]:
    return [START + timedelta(days=n) for n in range(count)]


def test_needs_two_gaps_before_estimating() -> None:
    assert delay_until_next_poll(daily(2), START + 25 * HOUR, HOUR) is None
    assert estimate_cadence(daily(3)) == timedelta(days=1)


def test_idles_until_shortly_before_the_next_reading() -> None:
    seen = daily(4)
    # 24 h cadence with a 4.8 h lead: polling resumes 19.2 h after the last one.
    assert delay_until_next_poll(seen, seen[-1] + HOUR, HOUR) == timedelta(hours=18.2)


def test_polls_normally_inside_the_window_and_when_overdue() -> None:
    seen = daily(4)
    assert delay_until_next_poll(seen, seen[-1] + 20 * HOUR, HOUR) == HOUR
    assert delay_until_next_poll(seen, seen[-1] + 40 * HOUR, HOUR) == HOUR


def test_never_polls_faster_than_configured() -> None:
    seen = [START + n * 2 * HOUR for n in range(5)]
    assert delay_until_next_poll(seen, seen[-1], 6 * HOUR) == 6 * HOUR


def test_corrected_readings_do_not_count_as_gaps() -> None:
    seen = [*daily(3), START + timedelta(days=2, minutes=10)]
    assert estimate_cadence(seen) == timedelta(days=1)


def test_appearance_is_between_the_two_polls() -> None:
    assert appearance_time(START, START + 2 * HOUR) == START + HOUR
    assert appearance_time(None, START) == START
