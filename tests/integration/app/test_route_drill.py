"""The kill switch drill over several routes (REQ-LEAD-BRK-8).

One working order rests at each route, the kill switch stops everything,
and the drill records for each route how long its cancel took, also when
one route never answers."""

from __future__ import annotations

import json

import pytest

from stonks.app.drills import run_kill_switch_drill_scratch, run_route_drill_scratch
from stonks.production.drills import (
    SilentWorkingBroker,
    SimulatedWorkingBroker,
    latest_drill,
)
from stonks.store.state import SqliteState


def test_three_routes_are_each_timed_and_the_run_is_recorded(settings):
    routes = {name: SimulatedWorkingBroker() for name in ("ibkr", "etoro", "alpaca")}
    report = run_route_drill_scratch(settings, routes=routes, route_seconds=5.0)

    assert report.passed, report.to_dict()
    assert [r.route for r in report.routes] == ["ibkr", "etoro", "alpaca"]
    for line in report.routes:
        assert line.cancelled and not line.queued
        assert line.seconds is not None and 0 <= line.seconds < 5.0
    assert report.engage_seconds < 5.0
    with SqliteState(settings.state.path) as state:
        row = state.sql("SELECT broker, passed, report_json FROM kill_switch_drills")[-1]
        assert row["passed"] == 1
        assert row["broker"] == "routes:alpaca,etoro,ibkr"
        stored = json.loads(row["report_json"])
        assert [r["route"] for r in stored["routes"]] == ["ibkr", "etoro", "alpaca"]
        # it never checked that new orders stop, so it opens no live stage
        assert latest_drill(state, "pf_any") is None


def test_a_failed_route_drill_closes_the_live_gate_and_only_a_full_drill_opens_it(settings):
    three = lambda: {n: SimulatedWorkingBroker() for n in "ab"} | {"c": SilentWorkingBroker()}  # noqa: E731
    assert not run_route_drill_scratch(settings, routes=three(), route_seconds=0.3).passed

    def latest() -> bool:
        with SqliteState(settings.state.path) as state:
            found = latest_drill(state, "pf_any")
        assert found is not None
        return found.passed

    assert not latest()
    routes = {n: SimulatedWorkingBroker() for n in "abc"}
    assert run_route_drill_scratch(settings, routes=routes, route_seconds=5.0).passed
    assert not latest()
    assert run_kill_switch_drill_scratch(settings).passed
    assert latest()


def test_a_silent_route_is_queued_in_time_and_the_others_still_cancel(settings):
    silent = SilentWorkingBroker()
    routes = {
        "ibkr": SimulatedWorkingBroker(),
        "etoro": SimulatedWorkingBroker(),
        "kraken": silent,
    }
    report = run_route_drill_scratch(
        settings, routes=routes, route_seconds=0.5, silent={"kraken"}, record=False
    )

    assert silent.release.is_set()  # the drill lets it go before it returns
    assert report.engage_seconds < 1.5
    by_route = {r.route: r for r in report.routes}
    assert by_route["ibkr"].cancelled and by_route["etoro"].cancelled
    assert by_route["kraken"].queued and not by_route["kraken"].cancelled
    assert by_route["kraken"].ok  # expected to stay silent, and it was queued
    assert report.passed


def test_an_unexpected_silent_route_fails_the_drill(settings):
    routes = {
        "a": SimulatedWorkingBroker(),
        "b": SimulatedWorkingBroker(),
        "c": SilentWorkingBroker(),
    }
    report = run_route_drill_scratch(settings, routes=routes, route_seconds=0.3, record=False)
    assert not report.passed
    assert [r.route for r in report.routes if not r.ok] == ["c"]


def test_the_drill_needs_three_routes_and_no_live_broker(settings):
    with pytest.raises(ValueError, match="at least 3"):
        run_route_drill_scratch(settings, routes={"a": SimulatedWorkingBroker()}, record=False)
    live = SimulatedWorkingBroker()
    live.mode = "live"  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="live"):
        run_route_drill_scratch(
            settings,
            routes={"a": SimulatedWorkingBroker(), "b": SimulatedWorkingBroker(), "c": live},
            record=False,
        )
