"""Price alerts through the REST API (roadmap 20.2): your own rules only,
roles, validation, the operator check and the feed it writes."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.app.price_alerts import PriceAlertService
from stonks.calendars.store import CalendarStore
from stonks.ingest.calendar_schemas import EarningsEventRow
from stonks.notify.router import NotificationRouter
from stonks.store.lake import DuckDBLake
from stonks.streaming.access import key_holder

NOW = datetime(2026, 4, 1, 22, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _service(app):
    services = app.state.services
    services.price_alerts = PriceAlertService(
        services.context,
        clock=lambda: NOW,
        publisher=lambda state: NotificationRouter(state, {}).publish,
    )


def test_create_list_update_delete_your_own_rule(client, people):
    alice = people["alice"]
    made = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_above", "ticker": "up.us", "level": 150, "name": "breakout"},
        headers=alice["headers"],
    )
    assert made.status_code == 201, made.text
    rule = made.json()
    assert rule["ticker"] == "UP.US" and rule["target_kind"] == "ticker" and rule["enabled"]
    listed = client.get("/api/price-alerts", headers=alice["headers"]).json()
    assert [r["id"] for r in listed["items"]] == [rule["id"]]
    changed = client.patch(
        f"/api/price-alerts/{rule['id']}",
        json={"level": 160, "enabled": False},
        headers=alice["headers"],
    )
    assert changed.status_code == 200 and changed.json()["level"] == 160
    assert changed.json()["enabled"] is False
    gone = client.delete(f"/api/price-alerts/{rule['id']}", headers=alice["headers"])
    assert gone.status_code == 204
    assert client.get("/api/price-alerts", headers=alice["headers"]).json()["total"] == 0


def test_rules_are_private(client, people):
    alice, bob, ada = people["alice"], people["bob"], people["ada"]
    rid = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_below", "ticker": "UP.US", "level": 50},
        headers=alice["headers"],
    ).json()["id"]
    for who in (bob, ada):
        assert client.get(f"/api/price-alerts/{rid}", headers=who["headers"]).status_code == 404
        assert client.delete(f"/api/price-alerts/{rid}", headers=who["headers"]).status_code == 404
        assert client.get("/api/price-alerts", headers=who["headers"]).json()["total"] == 0


def test_a_viewer_reads_but_cannot_create(client, people):
    vic = people["vic"]
    assert client.get("/api/price-alerts", headers=vic["headers"]).status_code == 200
    r = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_above", "ticker": "UP.US", "level": 1},
        headers=vic["headers"],
    )
    assert r.status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"condition": "crosses_above", "ticker": "UP.US"},  # no level
        {"condition": "moves_pct", "ticker": "UP.US", "pct": 5},  # no window
        {"condition": "crosses_above", "level": 1},  # no target
        {"condition": "crosses_above", "ticker": "UP.US", "watchlist_id": "wl_x", "level": 1},
        {"condition": "crosses_above", "ticker": "=BAD", "level": 1},
    ],
)
def test_invalid_rules_are_refused(client, people, body):
    r = client.post("/api/price-alerts", json=body, headers=people["alice"]["headers"])
    assert r.status_code == 422


def test_a_watchlist_must_be_yours(client, people):
    alice, bob = people["alice"], people["bob"]
    wid = client.post(
        "/api/watchlists", json={"name": "mine", "tickers": ["UP.US"]}, headers=bob["headers"]
    ).json()["id"]
    r = client.post(
        "/api/price-alerts",
        json={"condition": "moves_pct", "watchlist_id": wid, "pct": 5, "window_days": 5},
        headers=alice["headers"],
    )
    assert r.status_code == 404


def test_the_operator_check_fires_into_the_owners_feed(client, people):
    alice, ada = people["alice"], people["ada"]
    # UP.US rises from 100 to 200 over the seeded window; the last two bars
    # straddle 199.5.
    rid = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_above", "ticker": "UP.US", "level": 199.5},
        headers=alice["headers"],
    ).json()["id"]
    assert client.post("/api/price-alerts/evaluate", headers=alice["headers"]).status_code == 403
    run = client.post("/api/price-alerts/evaluate", json={}, headers=ada["headers"])
    assert run.status_code == 200, run.text
    assert run.json()["fired"] == 1 and run.json()["checked"] == 1
    events = client.get("/api/price-alerts/events", headers=alice["headers"]).json()
    assert events["total"] == 1 and events["items"][0]["rule_id"] == rid
    assert client.get("/api/price-alerts/events", headers=ada["headers"]).json()["total"] == 0
    feed = client.get("/api/notifications", headers=alice["headers"]).json()
    assert any("UP.US crossed above 199.5" in n["title"] for n in feed["items"])
    seen = client.get(f"/api/price-alerts/{rid}", headers=alice["headers"]).json()["last_seen"]
    assert seen["UP.US"]["observed_at"] == "2026-04-01"


def test_a_new_alert_fires_once_by_default_and_every_takes_a_cooldown(client, people):
    """REQ-NOTIF-PRICE-8: once by default, every with a cooldown (a day when
    none is given), and an optional end date."""
    alice = people["alice"]
    once = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_above", "ticker": "UP.US", "level": 150},
        headers=alice["headers"],
    ).json()
    assert once["trigger_mode"] == "once" and once["cooldown_hours"] is None
    assert once["expires_on"] is None
    every = client.post(
        "/api/price-alerts",
        json={
            "condition": "crosses_above",
            "ticker": "UP.US",
            "level": 150,
            "trigger_mode": "every",
            "expires_on": "2026-06-30",
        },
        headers=alice["headers"],
    ).json()
    assert every["trigger_mode"] == "every" and every["cooldown_hours"] == 24
    assert every["expires_on"] == "2026-06-30"
    changed = client.patch(
        f"/api/price-alerts/{every['id']}",
        json={"cooldown_hours": 72, "expires_on": None},
        headers=alice["headers"],
    ).json()
    assert changed["cooldown_hours"] == 72 and changed["expires_on"] is None
    back = client.patch(
        f"/api/price-alerts/{every['id']}", json={"trigger_mode": "once"}, headers=alice["headers"]
    ).json()
    assert back["trigger_mode"] == "once" and back["cooldown_hours"] is None


def test_an_end_date_in_the_past_is_refused(client, people):
    r = client.post(
        "/api/price-alerts",
        json={
            "condition": "crosses_above",
            "ticker": "UP.US",
            "level": 1,
            "expires_on": "2026-03-01",
        },
        headers=people["alice"]["headers"],
    )
    assert r.status_code in (400, 422)


def test_a_rule_says_whether_it_is_checked_during_the_day(client, app, people):
    """Only for the holder of the data key, while real-time prices come in."""
    ada, alice = people["ada"], people["alice"]
    for who in (ada, alice):
        made = client.post(
            "/api/price-alerts",
            json={"condition": "crosses_above", "ticker": "UP.US", "level": 150},
            headers=who["headers"],
        ).json()
        assert made["checked_during_day"] is False
    app.state.services.price_alerts.live_prices = lambda: "live"
    with app.state.services.context.state() as state:
        holder = key_holder(state)
    seen = {}
    for who in (ada, alice):
        [rule] = client.get("/api/price-alerts", headers=who["headers"]).json()["items"]
        seen[who["id"]] = rule["checked_during_day"]
    assert seen == {uid: uid == holder for uid in seen}
    assert seen[alice["id"]] is False


def test_a_rule_says_when_it_last_fired(client, people):
    """The alerts table shows Last fired and how often, without a second read."""
    alice, ada = people["alice"], people["ada"]
    rid = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_above", "ticker": "UP.US", "level": 199.5},
        headers=alice["headers"],
    ).json()["id"]
    fresh = client.get(f"/api/price-alerts/{rid}", headers=alice["headers"]).json()
    assert fresh["last_fired_at"] is None and fresh["times_fired"] == 0
    client.post("/api/price-alerts/evaluate", json={}, headers=ada["headers"])
    listed = client.get("/api/price-alerts", headers=alice["headers"]).json()["items"][0]
    assert listed["times_fired"] == 1
    fired = datetime.fromisoformat(listed["last_fired_at"].replace("Z", "+00:00"))
    assert fired.tzinfo is not None


def test_a_rule_turned_back_on_starts_from_the_next_price(client, app, people):
    """Nobody asked about the prices of the time it was off."""
    alice = people["alice"]
    rid = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_above", "ticker": "UP.US", "level": 150},
        headers=alice["headers"],
    ).json()["id"]
    context = app.state.services.context

    def seen() -> int:
        with context.state() as state:
            return len(state.sql("SELECT 1 FROM price_alert_state WHERE rule_id = ?", [rid]))

    with context.state() as state:
        state.execute(
            "INSERT INTO price_alert_state (rule_id, ticker, last_price, last_observed_at, armed)"
            " VALUES (?, 'UP.US', 100, '2026-03-02', 1)",
            [rid],
        )
    for body, left in (({"name": "x"}, 1), ({"enabled": False}, 1), ({"enabled": True}, 0)):
        r = client.patch(f"/api/price-alerts/{rid}", json=body, headers=alice["headers"])
        assert r.status_code == 200 and seen() == left


def test_an_event_rule_with_its_own_lead_time(client, people, settings):
    """REQ-NOTIF-EVENT-3: earnings within N days, on a ticker you need not hold."""
    alice = people["alice"]["headers"]
    with DuckDBLake(settings.lake.path) as lake:
        CalendarStore(lake).upsert_earnings(
            [
                EarningsEventRow(
                    ticker="UP.US", period_end=date(2026, 3, 31), report_date=date(2026, 4, 7)
                )
            ],
            source="fake",
        )
    body = {"condition": "earnings_within", "ticker": "UP.US"}
    for days in (None, 0, 31):
        bad = client.post("/api/price-alerts", json=body | {"days_ahead": days}, headers=alice)
        assert bad.status_code == 422, bad.text
    made = client.post("/api/price-alerts", json=body | {"days_ahead": 7}, headers=alice)
    assert made.status_code == 201, made.text
    rule = made.json()
    assert (rule["days_ahead"], rule["level"], rule["cooldown_hours"]) == (7, None, None)
    ran = client.post("/api/price-alerts/evaluate", json={}, headers=people["ada"]["headers"])
    assert ran.json()["fired"] == 1, ran.text
    [event] = client.get("/api/price-alerts/events", headers=alice).json()["items"]
    assert (event["price"], event["event_date"]) == (None, "2026-04-07")
    [notice] = client.get("/api/notifications", headers=alice).json()["items"]
    assert notice["title"] == "UP.US: earnings on 2026-04-07"
    ref = notice["deep_link"].partition("?alert=")[2]
    trigger = client.get(f"/api/alert-triggers/{ref}", headers=alice).json()
    assert (trigger["condition"], trigger["days_ahead"]) == ("earnings_within", 7)
    assert trigger["title"] == notice["title"]
    assert trigger["price"] == 200.0  # the close of the day it fired
    changed = client.patch(f"/api/price-alerts/{rule['id']}", json={"days_ahead": 3}, headers=alice)
    assert changed.json()["days_ahead"] == 3


def test_an_event_rule_needs_no_prices(client, people):
    """A date alert reads the calendars, so a ticker without closes is fine."""
    alice = people["alice"]["headers"]
    body = {"ticker": "NOPRICE.US"}
    price = body | {"condition": "crosses_above", "level": 5}
    assert client.post("/api/price-alerts", json=price, headers=alice).status_code == 422
    dates = body | {"condition": "ex_dividend_within", "days_ahead": 2}
    made = client.post("/api/price-alerts", json=dates, headers=alice)
    assert made.status_code == 201, made.text
    assert made.json()["fetch_job_id"] is None
