"""A fetched split or dividend reaches the lake once, whatever date the next
vendor gives it."""

from __future__ import annotations

from datetime import date

from stonks.store.corporate_actions import new_events

D = date(2026, 3, 18)


def _new(rows, known, **kw):
    return new_events(
        rows,
        known,
        day=lambda r: r[0],
        value=lambda r: r[1],
        **kw,
    )


def test_a_new_event_is_kept():
    assert _new([(D, 4.0)], {date(2020, 8, 31): 4.0}) == ((D, 4.0),)


def test_the_same_event_a_day_apart_is_one_event():
    assert _new([(D, 4.0)], {date(2026, 3, 17): 4.0}) == ()
    assert _new([(date(2026, 3, 20), 4.0)], {date(2026, 3, 16): 4.0}) == ()


def test_another_ratio_or_a_week_later_is_another_event():
    assert _new([(D, 4.0)], {date(2026, 3, 17): 2.0}) == ((D, 4.0),)
    weekly = date(2026, 3, 25)
    assert _new([(weekly, 0.1)], {D: 0.1}) == ((weekly, 0.1),)


def test_two_events_the_source_lists_itself_both_count():
    """The source names both days, so the stored one is not a moved copy."""
    rows = [(D, 0.1), (date(2026, 3, 19), 0.1)]
    assert _new(rows, {D: 0.1}) == (rows[1],)


def test_an_event_on_its_own_date_is_known_unless_it_may_be_corrected():
    assert _new([(D, 0.5)], {D: 0.51}) == ()
    assert _new([(D, 0.5)], {D: 0.51}, correct_known=True) == ((D, 0.5),)
