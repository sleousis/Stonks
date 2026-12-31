"""A price alert knows its ticker's prices (REQ-NOTIF-PRICE-9, -13, -14,
-15): the last close next to the level, a ticker with no closes refused
or fetched, the re-arm band and the flag for missing closes."""

from __future__ import annotations

import time

from stonks.store.state import SqliteState


def _wait_job(client, headers, job_id: str) -> dict:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish")


def test_the_quote_shows_the_last_close_with_its_day(client, people):
    alice = people["alice"]
    r = client.get("/api/price-alerts/quote?ticker=up.us", headers=alice["headers"])
    assert r.status_code == 200, r.text
    quote = r.json()
    assert quote["ticker"] == "UP.US" and quote["has_prices"] is True
    assert quote["last_close"] == 200.0 and quote["last_close_on"] == "2026-04-01"
    none = client.get("/api/price-alerts/quote?ticker=NEW.US", headers=alice["headers"]).json()
    assert none["has_prices"] is False and none["last_close"] is None
    # viewers may read it, like the rules
    vic = client.get("/api/price-alerts/quote?ticker=UP.US", headers=people["vic"]["headers"])
    assert vic.status_code == 200


def test_a_new_rule_shows_the_last_close_before_its_first_check(client, people):
    """REQ-NOTIF-PRICE-17: never "No price yet" when a close is stored."""
    alice = people["alice"]
    body = {"condition": "crosses_above", "ticker": "UP.US", "level": 250}
    made = client.post("/api/price-alerts", json=body, headers=alice["headers"])
    assert made.status_code == 201, made.text
    assert (made.json()["last_close"], made.json()["last_close_on"]) == (200.0, "2026-04-01")
    none = {**body, "ticker": "NEW.US", "if_no_prices": "save"}
    client.post("/api/price-alerts", json=none, headers=alice["headers"])
    rows = client.get("/api/price-alerts", headers=alice["headers"]).json()["items"]
    by_ticker = {r["ticker"]: r for r in rows}
    assert by_ticker["UP.US"]["last_seen"] == {}
    assert by_ticker["UP.US"]["last_close"] == 200.0
    assert by_ticker["NEW.US"]["last_close"] is None


def test_a_rule_on_a_ticker_without_closes_is_refused_by_default(client, people):
    alice = people["alice"]
    body = {"condition": "crosses_above", "ticker": "NEW.US", "level": 11}
    r = client.post("/api/price-alerts", json=body, headers=alice["headers"])
    assert r.status_code == 422
    assert "no daily prices for NEW.US" in r.text
    saved = client.post(
        "/api/price-alerts", json={**body, "if_no_prices": "save"}, headers=alice["headers"]
    )
    assert saved.status_code == 201 and saved.json()["fetch_job_id"] is None
    # a watchlist rule is never refused: its list can change
    lists = client.post(
        "/api/watchlists", json={"name": "new", "tickers": ["NEW.US"]}, headers=alice["headers"]
    )
    assert lists.status_code == 201, lists.text
    on_list = {"condition": "crosses_above", "watchlist_id": lists.json()["id"], "level": 11}
    assert (
        client.post("/api/price-alerts", json=on_list, headers=alice["headers"]).status_code == 201
    )


def test_asking_to_fetch_saves_the_rule_and_fetches_its_closes(client, people):
    alice = people["alice"]
    body = {
        "condition": "crosses_above",
        "ticker": "NEW.US",
        "level": 11,
        "if_no_prices": "fetch",
    }
    r = client.post("/api/price-alerts", json=body, headers=alice["headers"])
    assert r.status_code == 201, r.text
    job_id = r.json()["fetch_job_id"]
    assert job_id
    job = _wait_job(client, alice["headers"], job_id)
    assert job["kind"] == "price_alert_prices" and job["status"] == "succeeded", job
    quote = client.get("/api/price-alerts/quote?ticker=NEW.US", headers=alice["headers"]).json()
    assert quote["has_prices"] is True and quote["last_close"] == 10.5


def test_a_fetch_over_the_days_credits_saves_no_rule(client, people, settings):
    """The person gets the reason, and trying again tomorrow makes one alert
    and not two."""
    settings.accounts.quotas.vendor_credits_per_day = 0
    alice = people["alice"]
    body = {"condition": "crosses_above", "ticker": "NEW.US", "level": 11, "if_no_prices": "fetch"}
    r = client.post("/api/price-alerts", json=body, headers=alice["headers"])
    assert r.status_code == 429, r.text
    assert client.get("/api/price-alerts", headers=alice["headers"]).json()["items"] == []


def test_a_ticker_with_closes_needs_no_fetch(client, people):
    alice = people["alice"]
    body = {"condition": "crosses_above", "ticker": "UP.US", "level": 300, "if_no_prices": "fetch"}
    made = client.post("/api/price-alerts", json=body, headers=alice["headers"]).json()
    assert made["fetch_job_id"] is None


def test_the_rearm_band_defaults_and_can_change(client, people):
    alice = people["alice"]
    made = client.post(
        "/api/price-alerts",
        json={"condition": "crosses_above", "ticker": "UP.US", "level": 300},
        headers=alice["headers"],
    ).json()
    assert made["rearm_pct"] == 0.5
    changed = client.patch(
        f"/api/price-alerts/{made['id']}", json={"rearm_pct": 2}, headers=alice["headers"]
    )
    assert changed.status_code == 200 and changed.json()["rearm_pct"] == 2
    bad = client.patch(
        f"/api/price-alerts/{made['id']}", json={"rearm_pct": -1}, headers=alice["headers"]
    )
    assert bad.status_code == 422


def test_a_rule_without_closes_is_flagged_on_the_rule(client, people, settings):
    alice = people["alice"]
    made = client.post(
        "/api/price-alerts",
        json={
            "condition": "crosses_above",
            "ticker": "GONE.US",
            "level": 1,
            "if_no_prices": "save",
        },
        headers=alice["headers"],
    ).json()
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE price_alert_rules SET no_price_runs = 5,"
            " no_price_tickers_json = '[\"GONE.US\"]' WHERE id = ?",
            [made["id"]],
        )
    view = client.get(f"/api/price-alerts/{made['id']}", headers=alice["headers"]).json()
    assert view["missing_prices"] is True and view["no_price_tickers"] == ["GONE.US"]
    assert view["no_price_runs"] == 5


def test_an_intraday_check_leaves_the_app_s_own_stream_to_the_app(client, people):
    r = client.post(
        "/api/price-alerts/evaluate",
        json={"as_of": "2026-04-01", "intraday": True},
        headers=people["ada"]["headers"],
    )
    assert r.status_code == 200, r.text
    assert r.json()["skipped"].startswith("the app checks") and r.json()["intraday"]
