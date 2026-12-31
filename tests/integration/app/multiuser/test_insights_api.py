"""Portfolio insights over HTTP (roadmap 15.4): a simulated book and a synced
broker account, strategy agreement, and who may see what."""

from __future__ import annotations

import pytest

from stonks.accounts import PortfolioRepository, Role
from stonks.accounts.scope import Scope
from stonks.store.state import SqliteState
from tests.integration.app.test_api import AUTH


def _portfolio(path, user_id: str, name: str, kind: str = "simulated") -> str:
    with SqliteState(path) as state:
        scope = Scope(user_id=user_id, role=Role.TRADER)
        return PortfolioRepository(state).create(scope, name=name, kind=kind).id  # type: ignore[arg-type]


def _snapshot(path, portfolio_id: str, day: str, cash: float, positions: str, total: float,
              source: str = "tick") -> int:  # fmt: skip
    with SqliteState(path) as state:
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [f"{day}T21:00:00+00:00", day, cash, positions, total, portfolio_id, source],
        )
        return int(state.sql("SELECT MAX(id) FROM portfolio_snapshots")[0][0])


@pytest.fixture
def alice_book(settings, people) -> str:
    """Alice's simulated book: 10 UP.US and 100 FLAT.US plus cash, with two
    days of history."""
    pid = _portfolio(settings.state.path, people["alice"]["id"], "Alice main")
    _snapshot(settings.state.path, pid, "2026-03-30", 5_000.0, "{}", 5_000.0)
    _snapshot(
        settings.state.path, pid, "2026-03-31", 1_000.0, '{"UP.US": 10, "FLAT.US": 100}', 8_000.0
    )
    return pid


def test_insights_of_a_simulated_book(client, people, alice_book):
    alice = people["alice"]["headers"]
    body = client.get(
        "/api/insights", params={"portfolio_id": alice_book, "benchmark": "UP.US"}, headers=alice
    ).json()
    assert body["portfolio_id"] == alice_book and body["source"] == "tick"
    tickers = {s["key"]: s for s in body["allocation"]["ticker"]}
    assert set(tickers) == {"UP.US", "FLAT.US", "cash"}
    assert tickers["FLAT.US"]["value"] == pytest.approx(5_000.0)
    classes = {s["key"] for s in body["allocation"]["asset_class"]}
    assert classes == {"equity", "cash"}
    assert body["exposure"]["benchmark"] == "UP.US"
    assert body["exposure"]["gross"] == pytest.approx(body["exposure"]["net"])
    # UP.US has beta 1 to itself; FLAT.US never moves, so beta 0.
    up_weight = tickers["UP.US"]["weight"]
    assert body["exposure"]["beta"] == pytest.approx(up_weight)
    periods = {p["period"]: p for p in body["pnl"]}
    assert periods["1d"]["change"] == pytest.approx(3_000.0)
    assert periods["1m"]["change"] is None
    assert body["risk"]["concentration"]["holdings"] == 2
    assert body["risk"]["holdings"]["observations"] > 20
    assert body["risk"]["history"] is None  # two days are not enough


def test_missing_benchmark_is_a_note_not_an_error(client, people, alice_book):
    body = client.get(
        "/api/insights", params={"portfolio_id": alice_book}, headers=people["alice"]["headers"]
    ).json()
    assert body["exposure"]["beta"] is None
    assert any("SPY.US" in n for n in body["notes"])


def test_insights_of_a_synced_broker_account(client, settings, people):
    path = settings.state.path
    pid = _portfolio(path, people["alice"]["id"], "Broker", kind="broker")
    snap = _snapshot(path, pid, "2026-03-31", 500.0, '{"UP.US": 2}', 1_100.0, source="sync")
    with SqliteState(path) as state:
        for raw, ticker, qty, price, value in [
            ("UP", "UP.US", 2, 150.0, 300.0),
            ("XYZ123", None, 3, 100.0, 300.0),
        ]:
            state.execute(
                "INSERT INTO broker_positions (snapshot_id, portfolio_id, raw_symbol, ticker,"
                " quantity, price, market_value, currency) VALUES (?, ?, ?, ?, ?, ?, ?, 'usd')",
                [snap, pid, raw, ticker, qty, price, value],
            )
    body = client.get(
        "/api/insights", params={"portfolio_id": pid}, headers=people["alice"]["headers"]
    ).json()
    assert body["source"] == "sync"
    assert body["uncovered"] == ["XYZ123"]
    assert body["total_value"] == pytest.approx(1_100.0)
    tickers = {s["key"]: s["value"] for s in body["allocation"]["ticker"]}
    assert tickers == {"UP.US": 300.0, "XYZ123": 300.0, "cash": 500.0}
    currencies = {s["key"] for s in body["allocation"]["currency"]}
    assert currencies == {"USD"}
    assert any("no matching ticker" in n for n in body["notes"])

    agreement = client.get(
        "/api/insights/agreement", params={"portfolio_id": pid}, headers=people["alice"]["headers"]
    ).json()
    rows = {r["symbol"]: r for r in agreement["holdings"]}
    assert rows["XYZ123"]["opinions"][0]["stance"] == "not_applicable"


def test_strategy_agreement_of_the_default_book(client):
    body = client.get("/api/insights/agreement", headers=AUTH).json()
    assert body["portfolio_id"] == "pf_default"
    assert body["strategies"] == ["bah_active"]
    up = next(r for r in body["holdings"] if r["symbol"] == "UP.US")
    opinion = up["opinions"][0]
    assert opinion["strategy_id"] == "bah_active" and opinion["stance"] == "agree"
    assert opinion["reason"] == "Leans long." and up["agree"] == 1
    assert body["as_of"] is not None


def test_empty_portfolio(client, settings, people):
    pid = _portfolio(settings.state.path, people["bob"]["id"], "Empty")
    body = client.get(
        "/api/insights", params={"portfolio_id": pid}, headers=people["bob"]["headers"]
    ).json()
    assert body["source"] is None and body["pnl"] == []
    assert body["risk"]["concentration"]["holdings"] == 0
    agreement = client.get(
        "/api/insights/agreement", params={"portfolio_id": pid}, headers=people["bob"]["headers"]
    ).json()
    assert agreement["holdings"] == [] and agreement["as_of"] is None


@pytest.mark.parametrize("route", ["/api/insights", "/api/insights/agreement"])
@pytest.mark.parametrize("who", ["bob", "vic", "ada"])
def test_other_peoples_insights_are_not_found(client, people, alice_book, route, who):
    resp = client.get(route, params={"portfolio_id": alice_book}, headers=people[who]["headers"])
    assert resp.status_code == 404
    assert "UP.US" not in resp.text


def test_admins_get_totals_without_holdings(client, people, alice_book, settings):
    # three traders besides the admin, so the sums reveal nobody (BE-43)
    for who in ("bob", "vic"):
        pid = _portfolio(settings.state.path, people[who]["id"], f"{who} main")
        _snapshot(settings.state.path, pid, "2026-03-31", 100.0, "{}", 100.0)
    resp = client.get("/api/insights/totals", headers=people["ada"]["headers"])
    assert resp.status_code == 200
    body = resp.json()
    assert body["portfolios"] >= 2 and body["owners"] >= 2
    assert "UP.US" not in resp.text and "FLAT.US" not in resp.text
    assert {s["key"] for s in body["asset_class"]} <= {"equity", "cash", "unknown"}
    for who in ("alice", "vic"):
        denied = client.get("/api/insights/totals", headers=people[who]["headers"])
        assert denied.status_code == 403


def test_insights_need_a_credential(client, alice_book):
    assert client.get("/api/insights").status_code == 401


def test_look_through_splits_a_held_fund(client, settings, people):
    """Alice holds UP.US and FLAT.US, and FLAT.US is a fund that owns half
    UP.US (roadmap 23.14)."""
    from datetime import date, datetime

    import pandas as pd

    from stonks.store.lake import DuckDBLake

    pid = _portfolio(settings.state.path, people["alice"]["id"], "Alice funds")
    _snapshot(settings.state.path, pid, "2026-03-31", 0.0, '{"UP.US": 10, "FLAT.US": 100}', 1.0)
    lake = DuckDBLake(settings.lake.path)
    lake.upsert_fund_holdings(
        pd.DataFrame(
            [
                {
                    "fund": "FLAT.US",
                    "holding": "UP.US",
                    "as_of": date(2026, 3, 1),
                    "source": "fake",
                    "weight": 0.5,
                    "sector": "Technology",
                    "country": "US",
                },
            ]
        ),
        known_at=datetime(2026, 3, 2),
    )
    lake.close()
    alice = people["alice"]["headers"]
    res = client.get("/api/insights/look-through", params={"portfolio_id": pid}, headers=alice)
    assert res.status_code == 200, res.text
    body = res.json()
    lt = body["look_through"]
    up = next(n for n in lt["names"] if n["key"] == "UP.US")
    flat_value = lt["funds"][0]["value"]
    assert lt["funds"][0]["fund"] == "FLAT.US"
    assert up["fund_value"] == pytest.approx(flat_value * 0.5)
    assert up["funds"] == ["FLAT.US"]
    assert any(s["key"] == "not listed" for s in lt["sector"])
    assert any("Not in the fund list" in n for n in body["notes"])
    assert body["funds_without_list"] == []
    # REQ-API-LIST-5: a day before the list was known reads no list (P12).
    before = client.get(
        "/api/insights/look-through",
        params={"portfolio_id": pid, "as_of": "2026-03-01"},
        headers=alice,
    ).json()
    assert before["as_of"] == "2026-03-01"
    assert before["look_through"]["funds"] == []
    # Bob may not read Alice's book.
    bob = people["bob"]["headers"]
    other = client.get("/api/insights/look-through", params={"portfolio_id": pid}, headers=bob)
    assert other.status_code == 404


def test_a_holding_with_no_price_is_named_in_both_views(client, settings, people):
    """REQ-BOOKS-ST-2: the count and the names come as data, so the console
    can mark the figures as partial instead of hiding it in a note."""
    pid = _portfolio(settings.state.path, people["alice"]["id"], "Alice partial")
    _snapshot(settings.state.path, pid, "2026-03-31", 10.0, '{"UP.US": 1, "GONE.US": 2}', 1.0)
    alice = people["alice"]["headers"]
    for path in ("/api/insights", "/api/insights/look-through"):
        body = client.get(path, params={"portfolio_id": pid}, headers=alice).json()
        assert body["unpriced"] == ["GONE.US"], path
        assert not any("no price" in n for n in body["notes"]), path


def test_stale_inputs_say_the_day_the_figures_are_as_of(client, settings, people):
    """REQ-BOOKS-ST-3: an old trading run or price, and an old exchange rate,
    each come with the day to show. A fresh rate says nothing."""
    from datetime import UTC, date, datetime, timedelta

    import pandas as pd

    from stonks.store.lake import DuckDBLake

    pid = _portfolio(settings.state.path, people["alice"]["id"], "Alice stale")
    _snapshot(settings.state.path, pid, "2026-03-31", 10.0, '{"UP.US": 1}', 1.0)
    alice = people["alice"]["headers"]

    def read() -> dict:
        res = client.get("/api/insights", params={"portfolio_id": pid}, headers=alice)
        assert res.status_code == 200, res.text
        return res.json()

    body = read()
    assert body["stale_day"] is not None and body["stale_day"] <= "2026-03-31"
    assert body["fx_stale_day"] is None  # one currency, no rate needed

    def rate(day: date) -> None:
        with DuckDBLake(settings.lake.path) as lake:
            lake.con.execute("UPDATE instruments SET currency = 'GBP' WHERE id = 'UP.US'")
            lake.upsert_fx_rates(
                pd.DataFrame(
                    [
                        {
                            "base_currency": "GBP",
                            "quote_currency": body["currency"],
                            "observation_date": day,
                            "rate": 1.2,
                            "source": "fake",
                        }
                    ]
                )
            )

    today = datetime.now(UTC).date()
    old = today - timedelta(days=30)
    rate(old)
    assert read()["fx_stale_day"] == old.isoformat()
    rate(today - timedelta(days=1))
    assert read()["fx_stale_day"] is None


def test_look_through_names_a_fund_without_a_list(client, settings, people):
    """A held ETF with no holdings list is named, so the console can tag it."""
    from stonks.store.lake import DuckDBLake

    pid = _portfolio(settings.state.path, people["alice"]["id"], "Alice plain funds")
    _snapshot(settings.state.path, pid, "2026-03-31", 0.0, '{"UP.US": 10, "FLAT.US": 100}', 1.0)
    lake = DuckDBLake(settings.lake.path)
    lake.sql("DELETE FROM instruments WHERE id = 'FLAT.US'")
    lake.sql(
        "INSERT INTO instruments (id, asset_class, security_type) VALUES ('FLAT.US', 'equity', 'etf')"
    )
    lake.close()
    alice = people["alice"]["headers"]
    body = client.get(
        "/api/insights/look-through", params={"portfolio_id": pid}, headers=alice
    ).json()
    assert body["funds_without_list"] == ["FLAT.US"]


def test_look_through_lists_a_synced_holding_with_no_ticker(client, settings, people):
    """REQ-BOOKS-LT-9: a synced account's fund with no matching ticker is
    listed as not looked through, with its value, and is never dropped."""
    path = settings.state.path
    pid = _portfolio(path, people["alice"]["id"], "Broker funds", kind="broker")
    snap = _snapshot(path, pid, "2026-03-31", 500.0, '{"UP.US": 2}', 1_100.0, source="sync")
    with SqliteState(path) as state:
        for raw, ticker, qty, price, value in [
            ("UP", "UP.US", 2, 150.0, 300.0),
            ("IE00WORLD", None, 3, 100.0, 300.0),
        ]:
            state.execute(
                "INSERT INTO broker_positions (snapshot_id, portfolio_id, raw_symbol, ticker,"
                " quantity, price, market_value, currency) VALUES (?, ?, ?, ?, ?, ?, ?, 'usd')",
                [snap, pid, raw, ticker, qty, price, value],
            )
    body = client.get(
        "/api/insights/look-through",
        params={"portfolio_id": pid},
        headers=people["alice"]["headers"],
    ).json()
    assert body["not_looked_through"] == [{"symbol": "IE00WORLD", "value": 300.0}]
    names = {n["key"]: n["value"] for n in body["look_through"]["names"]}
    assert names["IE00WORLD"] == pytest.approx(300.0)
    assert body["total_value"] == pytest.approx(1_100.0)
    assert any("not looked through" in n for n in body["notes"])


def _manual_fill(path, pid: str, cid: str, side: str, qty: float, price: float, at: str) -> None:
    with SqliteState(path) as state:
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id, origin) VALUES (?, 'UP.US', ?, ?, 'market',"
            " 'filled', ?, ?, ?, 'manual')",
            [cid, side, qty, at, at, pid],
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, 'UP.US', ?, ?, 0, ?, ?)",
            [cid, qty, price, at, pid],
        )


def test_behaviour_report_of_manual_trades(client, people, settings, alice_book):
    path = settings.state.path
    _manual_fill(path, alice_book, "manual:a:1", "buy", 10, 100.0, "2026-03-02T15:00:00+00:00")
    _manual_fill(path, alice_book, "manual:a:2", "sell", 10, 90.0, "2026-03-04T15:00:00+00:00")
    _manual_fill(path, alice_book, "manual:a:3", "buy", 5, 90.0, "2026-03-04T16:00:00+00:00")
    _manual_fill(path, alice_book, "manual:a:4", "sell", 5, 95.0, "2026-03-05T15:00:00+00:00")
    alice = people["alice"]["headers"]
    r = client.get("/api/insights/behaviour", params={"portfolio_id": alice_book}, headers=alice)
    assert r.status_code == 200, r.text
    body = r.json()
    # two trades are too few for a rate (REQ-BOOKS-INS-13)
    assert body["trades"] == 2 and body["win_rate"] is None
    assert body["min_rate_trades"] == 5
    assert body["total_pnl"] == -100.0 + 25.0
    assert body["revenge"]["trades"] == 1
    assert body["sources"] == {"manual": 4}
    assert {b["label"] for b in body["versus_strategies"]} == {"with", "against", "no_view"}
    later = client.get(
        "/api/insights/behaviour",
        params={"portfolio_id": alice_book, "since": "2026-03-05"},
        headers=alice,
    ).json()
    assert later["trades"] == 0
    bob = client.get(
        "/api/insights/behaviour",
        params={"portfolio_id": alice_book},
        headers=people["bob"]["headers"],
    )
    assert bob.status_code == 404


def _strategy_history(path, sid: str, status: str, changes, signals) -> None:
    """A strategy with its logged status changes and stored UP.US signals."""
    with SqliteState(path) as state:
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at,"
            " updated_at) VALUES (?, 'x:Y', '{}', ?, '2025-12-01T00:00:00+00:00',"
            " '2026-03-20T00:00:00+00:00')",
            [sid, status],
        )
        for at, before, after in changes:
            state.execute(
                "INSERT INTO status_changes (strategy_id, kind, from_status, to_status, actor,"
                " reason, created_at) VALUES (?, 'status', ?, ?, 'test', 'test', ?)",
                [sid, before, after, at],
            )
        for day, score in signals:
            state.execute(
                "INSERT INTO signals (as_of, strategy_id, ticker, tick_id, score)"
                " VALUES (?, ?, 'UP.US', 't', ?)",
                [day, sid, score],
            )


@pytest.mark.parametrize("retired_at", ["2026-03-10T00:00:00+00:00", "2026-03-02T21:00:00+00:00"])
def test_behaviour_judges_an_entry_by_the_strategies_active_that_day(
    client, people, settings, alice_book, retired_at
):
    """REQ-BOOKS-INS-7: a strategy retired since (even later on the entry
    day) still counts for an entry made while it was active, and one
    switched on after the entry does not."""
    path = settings.state.path
    _strategy_history(
        path,
        "was_on",
        "retired",
        [
            ("2026-01-01T00:00:00+00:00", "shadow", "active"),
            (retired_at, "active", "retired"),
        ],
        [("2026-03-01", 0.5)],
    )
    _strategy_history(
        path,
        "new_on",
        "active",
        [("2026-03-20T00:00:00+00:00", "shadow", "active")],
        [("2026-03-01", -0.5)],
    )
    _manual_fill(path, alice_book, "manual:h:1", "buy", 10, 100.0, "2026-03-02T15:00:00+00:00")
    _manual_fill(path, alice_book, "manual:h:2", "sell", 10, 110.0, "2026-03-04T15:00:00+00:00")
    body = client.get(
        "/api/insights/behaviour",
        params={"portfolio_id": alice_book},
        headers=people["alice"]["headers"],
    ).json()
    trades = {b["label"]: b["trades"] for b in body["versus_strategies"]}
    assert trades.get("with") == 1
    assert not trades.get("against")


def test_behaviour_names_the_broker_trades_it_leaves_out(client, people, settings, alice_book):
    """REQ-BOOKS-ST-2: a broker trade with no known ticker is counted, not dropped."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_b1', ?, 'ibkr', 'active', '2026-01-01', '2026-01-01')",
            [people["alice"]["id"]],
        )
        state.execute(
            "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
            " provider_activity_id, kind, raw_symbol, quantity, price, amount, fee, currency,"
            " trade_date, synced_at) VALUES ('con_b1', ?, 'x', 'a1', 'trade', 'IE00WORLD', 5,"
            " 50.0, -250, 0, 'USD', '2026-03-03', '2026-03-04')",
            [alice_book],
        )
    body = client.get(
        "/api/insights/behaviour",
        params={"portfolio_id": alice_book},
        headers=people["alice"]["headers"],
    ).json()
    assert (body["unmatched_trades"], body["unmatched_symbols"]) == (1, ["IE00WORLD"])
    assert body["trades"] == 0


def test_behaviour_since_pairs_exits_with_entries_made_before_it(
    client, people, settings, alice_book
):
    """``since`` picks the trades entered on or after it. A sell of shares
    bought before it closes that older lot: it opens no short, and the
    buy back after it is a new long, not the cover of a phantom short."""
    path = settings.state.path
    _manual_fill(path, alice_book, "manual:s:1", "buy", 10, 100.0, "2026-01-05T15:00:00+00:00")
    _manual_fill(path, alice_book, "manual:s:2", "sell", 10, 110.0, "2026-02-02T15:00:00+00:00")
    _manual_fill(path, alice_book, "manual:s:3", "buy", 10, 105.0, "2026-02-10T15:00:00+00:00")
    _manual_fill(path, alice_book, "manual:s:4", "sell", 10, 120.0, "2026-02-20T15:00:00+00:00")
    body = client.get(
        "/api/insights/behaviour",
        params={"portfolio_id": alice_book, "since": "2026-02-01"},
        headers=people["alice"]["headers"],
    ).json()
    assert body["trades"] == 1
    assert body["total_pnl"] == pytest.approx(150.0)
    assert body["open_positions"] == 0


def test_behaviour_reads_the_lake_splits(client, people, settings, alice_book):
    """A 2:1 split between entry and exit (from the lake's stock_splits)
    makes one winning trip of 20 shares, not a loss and a phantom short."""
    import pandas as pd

    path = settings.state.path
    _manual_fill(path, alice_book, "manual:x:1", "buy", 10, 100.0, "2026-01-05T15:00:00+00:00")
    _manual_fill(path, alice_book, "manual:x:2", "sell", 20, 55.0, "2026-01-20T15:00:00+00:00")
    with client.app.state.services.context.lake() as lake:
        lake.upsert_stock_splits(
            pd.DataFrame(
                {"ticker": ["UP.US"], "date": [pd.Timestamp("2026-01-12")], "ratio": [2.0]}
            )
        )
    body = client.get(
        "/api/insights/behaviour",
        params={"portfolio_id": alice_book},
        headers=people["alice"]["headers"],
    ).json()
    assert body["trades"] == 1 and body["open_positions"] == 0
    assert body["total_pnl"] == pytest.approx(100.0)


def test_behaviour_counts_an_option_contract_multiplier(client, people, settings, alice_book):
    """An option fill's price is per share: one contract bought at 2.00 and
    sold at 3.00 makes 100, not 1."""
    contract = "UP.US:2026-06-19:C:100"
    with SqliteState(settings.state.path) as state:
        for cid, side, price, at in (
            ("manual:o:1", "buy", 2.0, "2026-01-05T15:00:00+00:00"),
            ("manual:o:2", "sell", 3.0, "2026-01-20T15:00:00+00:00"),
        ):
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id, origin) VALUES (?, ?, ?, 1, 'limit',"
                " 'filled', ?, ?, ?, 'manual')",
                [cid, contract, side, at, at, alice_book],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, ?, 1, ?, 0, ?, ?)",
                [cid, contract, price, at, alice_book],
            )
    body = client.get(
        "/api/insights/behaviour",
        params={"portfolio_id": alice_book},
        headers=people["alice"]["headers"],
    ).json()
    assert body["trades"] == 1
    assert body["total_pnl"] == pytest.approx(100.0)


def test_dashboard_and_insights_share_one_day_change(client, people, alice_book):
    """Visual audit M2: the P&L series (Dashboard, Today) and Insights read
    the headline value and day change from one service, so they agree."""
    alice = people["alice"]["headers"]
    pnl = client.get("/api/pnl", params={"portfolio_id": alice_book}, headers=alice).json()
    insights = client.get(
        "/api/insights", params={"portfolio_id": alice_book}, headers=alice
    ).json()
    assert pnl["day_change"] == insights["day_change"]
    assert insights["day_change"] == {
        "day": "2026-03-31",
        "previous_day": "2026-03-30",
        "value": 8_000.0,
        "change": 3_000.0,
        "change_pct": pytest.approx(0.6),
        "net_flows": 0.0,
        "currency": "USD",
        "stale": True,  # the snapshots are from March 2026
        "prices_from": "2026-03-31",
    }
    one_d = {p["period"]: p for p in insights["pnl"]}["1d"]
    assert one_d["gain"] == one_d["change"] == insights["day_change"]["change"]
    assert one_d["change_pct"] == insights["day_change"]["change_pct"]


def test_the_day_change_is_empty_on_both_across_a_gap(client, settings, people):
    pid = _portfolio(settings.state.path, people["alice"]["id"], "Gappy")
    _snapshot(settings.state.path, pid, "2026-03-01", 100.0, "{}", 100.0)
    _snapshot(settings.state.path, pid, "2026-03-31", 90.0, "{}", 90.0)
    alice = people["alice"]["headers"]
    pnl = client.get("/api/pnl", params={"portfolio_id": pid}, headers=alice).json()
    insights = client.get("/api/insights", params={"portfolio_id": pid}, headers=alice).json()
    assert pnl["day_change"] == insights["day_change"]
    assert insights["day_change"]["change"] is None
    assert {p["period"]: p for p in insights["pnl"]}["1d"]["change"] is None


def test_a_move_to_real_money_starts_a_new_return_series(client, settings, people):
    """REQ-BOOKS-INT-1: after the paper to real money change the P&L and
    returns read only the live days; the paper history stays readable,
    labelled paper."""
    path = settings.state.path
    pid = _portfolio(path, people["alice"]["id"], "Alice broker", kind="broker")
    for day, total in (("2026-03-02", 1_000.0), ("2026-03-03", 2_000.0), ("2026-03-04", 2_200.0)):
        _snapshot(path, pid, day, total, "{}", total)
    with SqliteState(path) as state:
        state.execute(
            "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction,"
            " actor, reason, gate_report_json, created_at) VALUES (?, 'broker_paper',"
            " 'live_small', 'promote', 'user:t', 'go', '{}', '2026-03-03T22:00:00+00:00')",
            [pid],
        )
    body = client.get(
        "/api/insights", params={"portfolio_id": pid}, headers=people["alice"]["headers"]
    ).json()
    assert body["series"] == "live" and body["series_start"] == "2026-03-03"
    months = {m["month"]: m["value"] for m in body["monthly_returns"]}
    assert months["2026-03"] == pytest.approx(0.10)  # 2,000 -> 2,200, not 1,000 -> 2,200
    [paper] = body["past_series"]
    assert paper["kind"] == "paper" and paper["end"] == "2026-03-03"
    assert paper["twr"] == pytest.approx(1.0)
    assert (paper["start_value"], paper["end_value"]) == (1_000.0, 2_000.0)
