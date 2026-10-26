"""
Predict when the portal will publish a tank's next reading.

Tank monitors report on a fixed schedule, usually daily, and the portal shows
each reading some time later. Each time a poll sees a new reading, the
coordinator records an estimate of when it appeared. The typical gap between
those times says when the next one is due, so polling can idle until shortly
before then instead of fetching unchanged data all day.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise
from statistics import median

# Appearances kept per tank
HISTORY_SIZE = 8
# Gaps shorter than this are corrections of the same reading, not a new one
MIN_GAP = timedelta(hours=1)
SHORTEST_CADENCE = timedelta(hours=2)
LONGEST_CADENCE = timedelta(days=7)
# Gaps needed before the estimate is trusted
MIN_GAPS = 2
# How early, as a share of the cadence, to resume regular polling
LEAD_SHARE = 0.2


def appearance_time(previous_poll: datetime | None, now: datetime) -> datetime:
    """Estimate when a reading first seen now appeared on the portal."""
    if previous_poll is None:
        return now
    return previous_poll + (now - previous_poll) / 2


def estimate_cadence(appearances: list[datetime]) -> timedelta | None:
    """Median gap between appearances, or None while history is too short."""
    gaps = [
        later - earlier
        for earlier, later in pairwise(sorted(appearances)[-HISTORY_SIZE:])
        if later - earlier >= MIN_GAP
    ]
    if len(gaps) < MIN_GAPS:
        return None
    return min(max(median(gaps), SHORTEST_CADENCE), LONGEST_CADENCE)


def delay_until_next_poll(
    appearances: list[datetime], now: datetime, poll_interval: timedelta
) -> timedelta | None:
    """
    How long one tank can wait before the next poll.

    Returns None when there is no estimate yet. Inside the expected window,
    and once a reading is overdue, the answer is the regular poll interval.
    """
    cadence = estimate_cadence(appearances)
    if cadence is None:
        return None
    lead = max(poll_interval, cadence * LEAD_SHARE)
    window_opens = max(appearances) + cadence - lead
    return max(min(window_opens - now, cadence), poll_interval)
