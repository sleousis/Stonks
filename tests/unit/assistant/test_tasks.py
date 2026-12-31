"""Tasks of a person's own: when they run, whether they tell (CHAT-TASK-1, -4)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, time

import pytest
from pydantic import ValidationError

from stonks.assistant import tasks
from stonks.assistant.tasks import DailySchedule, SessionSchedule

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def test_a_daily_task_follows_the_persons_clock():
    at = DailySchedule(at=time(8, 0), timezone="Europe/Athens")
    assert tasks.next_run(at, NOW) == datetime(2026, 12, 25, 6, 0, tzinfo=UTC)
    summer = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    assert tasks.next_run(at, summer) == datetime(2026, 7, 2, 5, 0, tzinfo=UTC)


def test_a_daily_task_on_chosen_days():
    mondays = DailySchedule(at=time(8, 0), timezone="UTC", weekdays=[0])
    assert tasks.next_run(mondays, NOW) == datetime(2026, 12, 28, 8, 0, tzinfo=UTC)


def test_a_session_task_skips_holidays_and_follows_an_early_close():
    # 24 December 2026: New York closes at 13:00 (18:00 UTC). The 25th is a holiday.
    after = SessionSchedule(calendar="XNYS", anchor="close", offset_minutes=30)
    assert tasks.next_run(after, NOW) == datetime(2026, 12, 24, 18, 30, tzinfo=UTC)
    before = SessionSchedule(calendar="XNYS", anchor="open", offset_minutes=-60)
    assert tasks.next_run(before, datetime(2026, 12, 24, 18, 0, tzinfo=UTC)) == datetime(
        2026, 12, 28, 13, 30, tzinfo=UTC
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "daily", "at": "08:00", "timezone": "Mars/Base"},
        {"type": "daily", "at": "08:00", "timezone": "UTC", "weekdays": []},
        {"type": "daily", "at": "08:00", "timezone": "UTC", "weekdays": [7]},
        {"type": "session", "calendar": "24/7", "anchor": "close"},
        {"type": "session", "calendar": "NOPE", "anchor": "close"},
        {"type": "session", "calendar": "XNYS", "anchor": "close", "offsetMinutes": 5000},
        {"type": "interval", "every_minutes": 1},
    ],
)
def test_a_schedule_that_cannot_run_is_refused(bad):
    with pytest.raises(ValidationError):
        tasks.read_schedule(json.dumps(bad))


def test_a_schedule_reads_back_as_it_was_written():
    for s in (
        DailySchedule(at=time(8, 5), timezone="Europe/Athens", weekdays=[4, 0]),
        SessionSchedule(calendar="XETR", anchor="open", offset_minutes=-15),
    ):
        assert tasks.read_schedule(s.model_dump_json()) == s
    assert DailySchedule(at=time(8), timezone="UTC", weekdays=[4, 0, 4]).weekdays == [0, 4]


# ---- the condition -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "tell", "rest"),
    [
        ("SAP fell 4%.\n\nTELL: yes", True, "SAP fell 4%."),
        ("SAP is flat.\nTELL: no", False, "SAP is flat."),
        ("SAP is flat.\n**TELL: No.**\n", False, "SAP is flat."),
        ("`TELL: yes`", True, ""),
        # the last line counts, and a missing one tells: never silent by mistake
        ("TELL: no\nOn a second look it fell.\nTELL: yes", True, "On a second look it fell."),
        ("SAP fell 4%.", True, "SAP fell 4%."),
        ("Do not tell: no one asked.", True, "Do not tell: no one asked."),
    ],
)
def test_the_models_verdict_is_read_and_taken_out(text, tell, rest):
    assert tasks.verdict(text) == (tell, rest)


def test_the_question_carries_the_condition_in_its_own_language():
    assert tasks.prompt("How is SAP?", None) == "How is SAP?"
    assert tasks.prompt("How is SAP?", "it fell 3%").endswith("Tell me only when: it fell 3%")
    greek = tasks.prompt("Πώς πάει η SAP;", "έπεσε 3%")
    assert "Tell me" not in greek and greek.endswith("έπεσε 3%")


# ---- nothing changed ---------------------------------------------------------------


def _row(result, **more) -> tuple[str, str]:
    return "get_bars", json.dumps({"ok": True, "result": result, **more})


def test_the_same_data_reads_as_the_same_whenever_it_was_read():
    day1 = datetime(2026, 12, 26, 9, 0, tzinfo=UTC)
    day2 = datetime(2026, 12, 27, 9, 0, tzinfo=UTC)
    one = tasks.evidence(
        [_row({"close": 10, "as_of": "2026-12-26", "read_at": "2026-12-26T09:00:12+00:00"})], day1
    )
    two = tasks.evidence(
        [_row({"close": 10, "as_of": "2026-12-27", "read_at": "2026-12-27T09:00:40Z"})], day2
    )
    assert one is not None and one == two


def test_a_figure_or_a_date_that_moved_is_a_change():
    base = tasks.evidence([_row({"close": 10, "bar": "2026-12-23"})], NOW)
    assert tasks.evidence([_row({"close": 11, "bar": "2026-12-23"})], NOW) != base
    assert tasks.evidence([_row({"close": 10, "bar": "2026-12-22"})], NOW) != base


def test_the_order_of_the_reads_does_not_matter():
    a, b = _row({"close": 1}), _row({"close": 2})
    assert tasks.evidence([a, b], NOW) == tasks.evidence([b, a], NOW)


def test_no_read_or_a_failed_read_is_never_the_same():
    assert tasks.evidence([], NOW) is None
    failed = ("get_bars", json.dumps({"ok": False, "error": "timed out"}))
    assert tasks.evidence([_row({"close": 1}), failed], NOW) is None
    refused = ("get_portfolio", json.dumps({"ok": False, "error": "Not run: name one"}))
    assert tasks.evidence([_row({"close": 1}), refused], NOW) == tasks.evidence(
        [_row({"close": 1})], NOW
    )
