"""REQ-UX-XAREA-5, REQ-UX-XAREA-2 and REQ-UX-NAV-13 over HTTP: a price alert,
a screen alert and a signal link to the ticker's page with a reference the
console reads back as the same facts, and another person's reads as missing."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.app.price_alerts import PriceAlertService
from stonks.notify.router import NotificationRouter, notify_signal
from stonks.screener.alerts import ScreenAlertFinding, finding_event
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

NOW = datetime(2026, 4, 1, 22, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _service(app):
    services = app.state.services
    services.price_alerts = PriceAlertService(
        services.context,
        clock=lambda: NOW,
        publisher=lambda state: NotificationRouter(state, {}).publish,
    )


def _last_notice(client, who) -> dict:
    return client.get("/api/notifications", headers=who["headers"]).json()["items"][0]


def _fire_price_alert(client, people) -> tuple[str, dict, str]:
    """``(rule id, the notification, the alert reference in its link)``."""
    rid = client.post(
        "/api/price-alerts",
        json={
            "condition": "crosses_above",
            "ticker": "UP.US",
            "level": 199.5,
            "name": "breakout",
        },
        headers=people["alice"]["headers"],
    ).json()["id"]
    run = client.post("/api/price-alerts/evaluate", json={}, headers=people["ada"]["headers"])
    assert run.json()["fired"] == 1, run.text
    notice = _last_notice(client, people["alice"])
    path, _, ref = notice["deep_link"].partition("?alert=")
    assert path == "/charts/UP.US" and ref.startswith("price.")
    return rid, notice, ref


def test_a_price_alert_link_gives_the_facts_the_notification_stated(client, people):
    _, notice, ref = _fire_price_alert(client, people)
    alice = people["alice"]["headers"]
    got = client.get(f"/api/alert-triggers/{ref}", headers=alice)
    assert got.status_code == 200, got.text
    body = got.json()
    # Word for word what was sent.
    assert (body["title"], body["detail"]) == (notice["title"], notice["message"])
    assert body["kind"] == "price" and body["ticker"] == "UP.US"
    assert body["rule_name"] == "breakout" and body["rule_state"] == "same"
    assert body["condition"] == "crosses_above" and body["level"] == 199.5
    # The alert's price and day, next to the latest close and its day.
    assert body["price"] == 200.0 and body["price_as_of"] == "2026-04-01"
    assert body["last_price"] == 200.0 and body["last_price_as_of"] == "2026-04-01"
    # The lake knows no currency for it, so none is guessed (REQ-UX-MONEY-10).
    assert body["currency"] is None


def test_the_prices_name_the_unit_the_lake_quotes_them_in(client, people, settings):
    _, _, ref = _fire_price_alert(client, people)
    with DuckDBLake(settings.lake.path) as lake:
        lake.sql("UPDATE instruments SET currency = 'GBp' WHERE id = 'UP.US'")
    body = client.get(f"/api/alert-triggers/{ref}", headers=people["alice"]["headers"]).json()
    assert body["currency"] == "GBX"


def test_a_changed_or_deleted_rule_is_said_and_never_shown_as_the_one_that_fired(
    client, people, settings
):
    rid, notice, ref = _fire_price_alert(client, people)
    alice = people["alice"]["headers"]
    client.patch(f"/api/price-alerts/{rid}", json={"level": 250}, headers=alice)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE price_alert_rules SET updated_at = '2026-04-03T10:00:00+00:00' WHERE id = ?",
            [rid],
        )
    changed = client.get(f"/api/alert-triggers/{ref}", headers=alice).json()
    assert changed["rule_state"] == "changed"
    assert changed["level"] is None and changed["condition"] is None
    assert changed["title"] == notice["title"] and changed["price"] == 200.0


def test_another_persons_alert_reads_as_missing(client, people):
    _, notice, ref = _fire_price_alert(client, people)
    for who in ("bob", "vic", "ada"):
        headers = people[who]["headers"]
        assert client.get(f"/api/alert-triggers/{ref}", headers=headers).status_code == 404
        assert client.get(f"/api/notifications/{notice['id']}", headers=headers).status_code == 404
    mine = client.get(f"/api/notifications/{notice['id']}", headers=people["alice"]["headers"])
    assert mine.status_code == 200 and mine.json()["title"] == notice["title"]


@pytest.mark.parametrize("ref", ["price", "price.x", "order.1", "price.-1", "price.1.2"])
def test_a_reference_that_is_none_is_refused(client, people, ref):
    got = client.get(f"/api/alert-triggers/{ref}", headers=people["alice"]["headers"])
    assert got.status_code == 422


def test_a_number_no_row_can_have_reads_as_missing(client, people):
    """Larger than SQLite's integers: missing, never a server error."""
    headers, huge = people["alice"]["headers"], "9" * 20
    for path in (f"/api/alert-triggers/price.{huge}", f"/api/notifications/{huge}"):
        assert client.get(path, headers=headers).status_code == 404


def test_a_screen_alert_opens_its_first_new_name_and_links_the_rest(client, people, settings):
    alice = people["alice"]
    sid = client.post(
        "/api/screener/screens",
        json={"name": "Pricey", "spec": {"filters": [{"metric": "price", "min": 1}]}},
        headers=alice["headers"],
    ).json()["id"]
    finding = ScreenAlertFinding(
        screen_id=sid,
        owner_id=alice["id"],
        name="Pricey",
        as_of=date(2026, 3, 31),
        new=("UP.US", "DOWN.US"),
        matched=5,
    )
    with SqliteState(settings.state.path) as state:
        cur = state.execute(
            "INSERT INTO screen_alert_events (screen_id, owner_id, as_of, tickers_json, matched,"
            " created_at) VALUES (?, ?, '2026-03-31', '[\"UP.US\", \"DOWN.US\"]', 5,"
            " '2026-03-31T22:00:00+00:00')",
            [sid, alice["id"]],
        )
        event = finding_event(finding, int(cur.lastrowid))
        NotificationRouter(state, {}).publish(event)
    notice = _last_notice(client, alice)
    path, _, ref = notice["deep_link"].partition("?alert=")
    assert path == "/charts/UP.US"
    body = client.get(f"/api/alert-triggers/{ref}", headers=alice["headers"]).json()
    assert (body["title"], body["detail"]) == (notice["title"], notice["message"])
    assert body["tickers"] == ["UP.US", "DOWN.US"] and body["matched"] == 5
    assert body["screen_id"] == sid and body["rule_name"] == "Pricey"
    # The close of the day the screen ran, and a later latest close.
    assert body["price_as_of"] == "2026-03-31" and body["last_price_as_of"] == "2026-04-01"
    assert body["price"] < body["last_price"]
    other = client.get(
        f"/api/alert-triggers/{ref}", params={"ticker": "DOWN.US"}, headers=alice["headers"]
    )
    assert other.json()["ticker"] == "DOWN.US"
    missing = client.get(
        f"/api/alert-triggers/{ref}", params={"ticker": "ZZZ.US"}, headers=alice["headers"]
    )
    assert missing.status_code == 404


def test_a_signal_opens_the_ticker_with_the_signal_that_fired(client, people, settings):
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('mom', 'x.Y', '{}', 'active', '2026-01-01T00:00:00+00:00',"
            " '2026-01-01T00:00:00+00:00')"
        )
        state.execute(
            "INSERT INTO signal_events (as_of, strategy_id, ticker, kind, tick_id, created_at)"
            " VALUES ('2026-03-31', 'mom', 'UP.US', 'entry', 't1', '2026-03-31T22:00:00+00:00')"
        )
        [event] = state.sql("SELECT id FROM signal_events WHERE strategy_id = 'mom'")
        seen = []
        router = NotificationRouter(state, {})
        router.publish = seen.append  # type: ignore[method-assign, assignment]
        notify_signal(router, strategy_id="mom", ticker="UP.US", kind="entry", as_of="2026-03-31")
    assert seen[0].deep_link == f"/charts/UP.US?alert=signal.{event['id']}"
    body = client.get(f"/api/alert-triggers/signal.{event['id']}", headers=alice["headers"]).json()
    assert body["kind"] == "signal" and body["strategy_id"] == "mom"
    assert body["title"] == "Mom: buy UP.US" and body["price_as_of"] == "2026-03-31"
