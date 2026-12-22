"""A person's time zone and the words for a time in it (REQ-ACCT-ID-9)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.core.zones import clock_text, day_bounds, in_zone, known_zone, moment_text, zone_label

AT = datetime(2026, 12, 14, 23, 30, tzinfo=UTC)


def test_only_iana_names_are_known():
    assert known_zone("Europe/Athens") == "Europe/Athens"
    assert known_zone("UTC") == "UTC"
    assert known_zone("Asia/Calcutta") == "Asia/Calcutta"  # what some browsers send
    for bad in (None, "", "Mars/Olympus", "../../etc/passwd", "GMT+25"):
        assert known_zone(bad) is None


def test_a_time_names_its_zone():
    assert clock_text(AT, "Europe/Berlin") == "00:30 Berlin time"
    assert clock_text(AT) == "23:30 UTC"
    assert clock_text(AT.replace(tzinfo=None), "America/New_York") == "18:30 New York time"
    assert moment_text(AT, "Europe/Berlin") == "2026-12-15 00:30 Berlin time"


def test_an_unknown_zone_reads_as_utc_and_says_so():
    assert clock_text(AT, "Mars/Olympus") == "23:30 UTC"
    assert in_zone(AT, "Mars/Olympus") == AT


@pytest.mark.parametrize(
    ("zone", "label"),
    [
        ("UTC", "UTC"),
        ("Etc/UTC", "UTC"),
        ("America/Argentina/Buenos_Aires", "Buenos Aires time"),
    ],
)
def test_zone_labels(zone, label):
    assert zone_label(zone) == label


def test_a_day_follows_the_clock_changes():
    start, end = day_bounds(date(2026, 10, 25), "Europe/Berlin")
    assert start == datetime(2026, 10, 24, 22, 0, tzinfo=UTC)
    assert (end - start).total_seconds() == 25 * 3600
