# ruff: noqa: F811 - the calendar fixtures are imported and requested by name
"""The instrument page's facts (REQ-UNIV-MKT-9) and the forecast fan on a
ticker page, for traders only (REQ-ADV-FCAST-13, Owner ADV7)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.multiuser.test_calendars_api import (  # noqa: F401 - fixtures
    _refresh,
    app,
    calendar_source,
    client,
)


def test_overview_gathers_profile_dates_universes_and_screens(client, people, settings):
    _refresh(client, people["ada"]["headers"])
    alice = people["alice"]
    today = datetime.now(UTC).date()
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO universe_definitions (id, kind, name, spec_json, created_at, updated_at)"
            " VALUES ('growth', 'list', 'Growth', '{}', now(), now())"
        )
        lake.con.execute(
            "INSERT INTO universe_membership VALUES ('growth', 'UP.US', DATE '2020-01-01', NULL),"
            " ('gone', 'UP.US', DATE '2020-01-01', DATE '2021-01-01')"
        )
    with SqliteState(settings.state.path) as state:
        now = datetime.now(UTC).isoformat()
        state.execute(
            "INSERT INTO screens (id, owner_id, name, spec_json, created_at, updated_at)"
            " VALUES ('scr_1', ?, 'Movers', '{}', ?, ?)",
            [alice["id"], now, now],
        )
        state.execute(
            "INSERT INTO screen_alerts (screen_id, owner_id, created_at, updated_at)"
            " VALUES ('scr_1', ?, ?, ?)",
            [alice["id"], now, now],
        )
        state.execute(
            "INSERT INTO screen_alert_matches VALUES ('scr_1', 'UP.US', ?)", [today.isoformat()]
        )
    got = client.get("/api/market/instruments/UP.US", headers=alice["headers"])
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["profile"]["name"] == "Up Corp"
    assert body["profile"]["asset_class"] == "equity"
    assert body["next_earnings"]["ticker"] == "UP.US"
    assert body["next_dividend"] is None
    assert [u["id"] for u in body["universes"]] == ["growth"]
    assert body["universes"][0]["name"] == "Growth"
    assert [s["name"] for s in body["screens"]] == ["Movers"]
    # another person's screens stay theirs
    bob = client.get("/api/market/instruments/UP.US", headers=people["bob"]["headers"]).json()
    assert bob["screens"] == []
    assert (
        client.get("/api/market/instruments/NOPE.US", headers=alice["headers"]).status_code == 404
    )


def test_overview_on_a_past_day_reads_the_sector_known_then(client, people, settings):
    """REQ-API-LIST-5: the sector is revisable (P12), so a past day takes
    the label Stonks knew on it."""
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute("UPDATE instruments SET sector = 'Energy' WHERE id = 'UP.US'")
        lake.con.execute("DELETE FROM instrument_sector_versions WHERE ticker = 'UP.US'")
        lake.con.execute(
            "INSERT INTO instrument_sector_versions VALUES"
            " ('UP.US', 'Technology', NULL, TIMESTAMP '2025-01-01 00:00:00'),"
            " ('UP.US', 'Energy', NULL, TIMESTAMP '2026-02-01 00:00:00')"
        )
    h = people["vic"]["headers"]
    now = client.get("/api/market/instruments/UP.US", headers=h).json()
    assert now["profile"]["sector"] == "Energy"
    assert now["as_of"] == datetime.now(UTC).date().isoformat()
    past = client.get(
        "/api/market/instruments/UP.US", params={"as_of": "2025-06-30"}, headers=h
    ).json()
    assert past["profile"]["sector"] == "Technology"
    assert past["as_of"] == "2025-06-30"


def test_overview_drops_web_links_that_are_not_http(client, people, settings):
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "UPDATE instruments SET web_url = 'javascript:alert(1)' WHERE id = 'UP.US'"
        )
    body = client.get("/api/market/instruments/UP.US", headers=people["vic"]["headers"]).json()
    assert body["profile"]["web_url"] is None


def test_forecast_fan_is_for_traders_and_admins_only(client, people):
    vic = people["vic"]["headers"]
    assert client.get("/api/charts/UP.US/forecast", headers=vic).status_code == 403
    assert client.get("/api/charts/forecast-models", headers=vic).status_code == 403
    alice = people["alice"]["headers"]
    models = client.get("/api/charts/forecast-models", headers=alice).json()
    assert "ets" in [m["name"] for m in models]
    fan = client.get("/api/charts/UP.US/forecast", params={"horizon": 5}, headers=alice)
    assert fan.status_code == 200, fan.text
    body = fan.json()
    assert body["research_only"] is True
    assert body["model"] == "ets" and body["cutoff"] is None
    assert body["levels"] == [0.1, 0.3, 0.5, 0.7, 0.9]
    assert [s["step"] for s in body["steps"]] == [1, 2, 3, 4, 5]
    for step in body["steps"]:
        assert step["quantiles"] == sorted(step["quantiles"])
        assert datetime.fromisoformat(step["time"]).weekday() < 5
    assert body["steps"][0]["time"] > body["last_time"]
    admin = client.get("/api/charts/UP.US/forecast", headers=people["ada"]["headers"])
    assert admin.status_code == 200


def test_forecast_fan_refuses_unknown_and_pretrained_models(client, people):
    alice = people["alice"]["headers"]
    unknown = client.get("/api/charts/UP.US/forecast", params={"model": "nope"}, headers=alice)
    assert unknown.status_code == 422
    pretrained = client.get(
        "/api/charts/UP.US/forecast", params={"model": "chronos_bolt"}, headers=alice
    )
    assert pretrained.status_code == 422
    assert "lab" in json.dumps(pretrained.json())


def test_the_lab_lists_every_forecaster_with_what_it_needs(client, people):
    """REQ-ADV-FCAST-12: name, licence, cutoff, inputs and whether each is
    installed on this server (looks only: nothing loads or downloads)."""
    alice = people["alice"]["headers"]
    resp = client.get("/api/lab/forecasters", headers=alice)
    assert resp.status_code == 200, resp.text
    rows = {r["name"]: r for r in resp.json()}
    assert {"theta", "ets", "chronos_bolt", "kronos_small"} <= set(rows)
    theta = rows["theta"]
    assert theta["installed"] is True and theta["install_hint"] is None
    assert (theta["licence"], theta["cutoff"], theta["weights_cached"]) == (None, None, None)
    assert theta["inputs"] == "closes" and theta["pretrained"] is False
    bolt = rows["chronos_bolt"]
    assert (bolt["licence"], bolt["cutoff"]) == ("Apache-2.0", "2024-11-25")
    assert bolt["pretrained"] is True and isinstance(bolt["weights_cached"], bool)
    assert (bolt["installed"] and bolt["weights_cached"]) is (bolt["install_hint"] is None)
    assert rows["kronos_small"]["inputs"] == "ohlcv"
