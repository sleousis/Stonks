"""A portfolio's return series split at paper and real-money changes
(REQ-BOOKS-INT-1): a promotion to real money starts a new series, the
paper history before it stays readable and labelled paper."""

from __future__ import annotations

from datetime import date

from stonks.insights.series import StageEvent, series_of, stage_segments


def test_no_change_is_one_paper_series() -> None:
    assert [(s.kind, s.start, s.end) for s in stage_segments([])] == [("paper", None, None)]


def test_a_promotion_to_real_money_starts_a_live_series() -> None:
    events = [
        StageEvent(date(2026, 1, 10), "sim_paper", "broker_paper"),
        StageEvent(date(2026, 3, 2), "broker_paper", "live_small"),
        StageEvent(date(2026, 4, 1), "live_small", "live_scale"),  # still real money
    ]
    got = [(s.kind, s.start, s.end) for s in stage_segments(events)]
    assert got == [
        ("paper", None, date(2026, 3, 2)),
        ("live", date(2026, 3, 2), None),
    ]


def test_a_demotion_back_to_paper_starts_another_paper_series() -> None:
    events = [
        StageEvent(date(2026, 3, 2), "broker_paper", "live_small"),
        StageEvent(date(2026, 5, 4), "live_small", "broker_paper"),
    ]
    got = [(s.kind, s.start, s.end) for s in stage_segments(events)]
    assert got == [
        ("paper", None, date(2026, 3, 2)),
        ("live", date(2026, 3, 2), date(2026, 5, 4)),
        ("paper", date(2026, 5, 4), None),
    ]


def test_series_of_labels_a_day_and_the_change_day_starts_the_new_series() -> None:
    segments = stage_segments([StageEvent(date(2026, 3, 2), "broker_paper", "live_small")])
    assert series_of(segments, date(2026, 3, 1)).kind == "paper"
    assert series_of(segments, date(2026, 3, 2)).kind == "live"
    assert series_of(segments, date(2026, 9, 1)).kind == "live"


def test_points_of_a_segment_share_the_change_day_as_end_and_start() -> None:
    segments = stage_segments([StageEvent(date(2026, 3, 2), "broker_paper", "live_small")])
    points = [(date(2026, 3, d), float(100 + d)) for d in (1, 2, 3)]
    paper, live = segments
    assert [d.day for d, _ in paper.points(points)] == [1, 2]
    assert [d.day for d, _ in live.points(points)] == [2, 3]
