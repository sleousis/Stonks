"""Lines a person adds to a return chart (REQ-LEAD-GAP-8): the same first
and last day for all of them, and a missing one named with its reason."""

from __future__ import annotations

import pytest

from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH

URL = "/api/charts/returns"


@pytest.fixture(autouse=True)
def _books(settings, seeded):
    with SqliteState(settings.state.path) as state:
        state.execute("DELETE FROM shadow_portfolio_snapshots")
        for sid, days in (
            ("bah_shadow", {"2026-03-02": 10_000.0, "2026-03-10": 11_000.0, "2026-03-20": 9_000.0}),
            ("bah_active", {"2026-03-10": 10_000.0, "2026-03-20": 10_500.0}),
        ):
            for day, value in days.items():
                state.execute(
                    "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of,"
                    " taken_at, cash, positions_json, total_value) VALUES (?, ?, ?, ?, 0, '{}',"
                    " ?)",
                    [seeded["tick_id"], sid, day, f"{day}T21:00:00+00:00", value],
                )


def _get(client, **params):
    base = {"start": "2026-03-02", "end": "2026-03-20"}
    return client.get(URL, params={**base, **params}, headers=AUTH)


def test_a_ticker_and_a_strategy_over_exactly_the_charts_dates(client):
    got = _get(client, tickers="UP.US,DOWN.US", strategies="bah_shadow")
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["missing"] == []
    assert [(x["kind"], x["id"]) for x in view["lines"]] == [
        ("ticker", "UP.US"), ("ticker", "DOWN.US"), ("strategy", "bah_shadow"),
    ]  # fmt: skip
    for line in view["lines"]:
        assert line["points"][0] == {"day": "2026-03-02", "growth": 1.0}
        assert line["points"][-1]["day"] == "2026-03-20"
        assert line["total_return"] == pytest.approx(line["points"][-1]["growth"] - 1)
    up, down, book = view["lines"]
    assert up["name"] == "Up Corp" and up["total_return"] > 0 > down["total_return"]
    assert [p["growth"] for p in book["points"]] == pytest.approx([1.0, 1.1, 0.9])


def test_a_line_that_starts_later_is_named_never_shortened(client):
    view = _get(client, strategies="bah_active", tickers="NOPE.US").json()
    assert view["lines"] == []
    gone, late = view["missing"]
    assert (gone["id"], gone["reason"]) == ("NOPE.US", "unknown")
    assert (late["reason"], late["first_day"]) == ("starts_later", "2026-03-10")


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"tickers": "A.US,B.US,C.US", "strategies": "x,y"},
        {"tickers": "UP.US", "end": "2026-03-02"},
    ],
)
def test_no_lines_too_many_and_an_empty_range_are_refused(client, params):
    assert _get(client, **params).status_code == 422


def test_the_same_one_twice_counts_once(client):
    view = _get(client, tickers="UP.US,up.us, UP.US").json()
    assert [x["id"] for x in view["lines"]] == ["UP.US"]


def test_the_two_reruns_answer_over_the_api(client):
    ran = client.post("/api/health/real-money-records/run", json={}, headers=AUTH)
    assert ran.status_code == 200 and ran.json() == {"recorded": 0}
    done = client.post("/api/health/trial-reruns/run", json={"as_of": "2026-03-20"}, headers=AUTH)
    assert done.status_code == 200, done.text
    assert done.json()["failed"] == []


def test_the_tear_sheet_carries_the_rerun(client, settings, seeded):
    url = f"/api/strategies/{seeded['shadow_id']}/tearsheet"
    assert client.get(url, headers=AUTH).json()["rerun"] is None
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO trial_reruns (strategy_id, version, on_trial_since, through, missing,"
            " points_json, ran_at) VALUES (?, 'v', '2026-03-02', '2026-03-20', NULL,"
            " '[[\"2026-03-02\", 1.0], [\"2026-03-20\", 0.93]]', '2026-03-21T09:00:00+00:00')",
            [seeded["shadow_id"]],
        )
        state.execute(
            "INSERT INTO trial_rerun_moves (strategy_id, version, on_trial_since, day,"
            " old_growth, new_growth, found_at) VALUES (?, 'v', '2026-03-02', '2026-03-10', 1.1,"
            " 1.04, '2026-03-21T09:00:00+00:00')",
            [seeded["shadow_id"]],
        )
    rerun = client.get(url, headers=AUTH).json()["rerun"]
    assert (rerun["since"], rerun["through"]) == ("2026-03-02", "2026-03-20")
    assert rerun["points"][-1] == {"day": "2026-03-20", "growth": 0.93}
    assert (rerun["moves"][0]["old"], rerun["moves"][0]["new"]) == (1.1, 1.04)
