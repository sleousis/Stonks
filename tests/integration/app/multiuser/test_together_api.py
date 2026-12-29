"""What moves together and what carries the risk, over HTTP: a portfolio, a
watchlist, a typed list and a basket, and who may read them
(REQ-BOOKS-TOG-1 to -14)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role
from stonks.accounts.scope import Scope
from stonks.app.together import MAX_NAMES
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

ROUTE = "/api/insights/together"
LAST = date(2026, 3, 31)
DAYS = pd.bdate_range(end=LAST, periods=300)


def _path(seed: int, scale: float = 0.01) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0004, scale, len(DAYS))


CHIPS = _path(1, 0.02)
MOVES = {
    "CHIPA.US": CHIPS + _path(2, 0.006),
    "CHIPB.US": CHIPS + _path(3, 0.006),
    "POWER.US": _path(4, 0.007),
    "LONDON.LSE": _path(5, 0.009),
}
FUND = 0.6 * MOVES["CHIPA.US"] + 0.4 * MOVES["POWER.US"]


def _closes(moves: np.ndarray, start: float = 100.0) -> pd.Series:
    return pd.Series(start * np.cumprod(1 + moves), index=DAYS)


@pytest.fixture
def market(settings, seeded) -> None:
    """A year and a bit of made-up prices, one fund list and the pound's rate
    of every day."""
    series = {t: _closes(m) for t, m in MOVES.items()}
    series["LONDON.LSE"] = series["LONDON.LSE"] * 100  # quoted in pence
    series["FUND.US"] = _closes(FUND)
    series["BARE.US"] = _closes(_path(8))  # no currency is stored for it
    series["FRESH.US"] = _closes(_path(6)).iloc[-15:]
    frames = [
        pd.DataFrame(
            {
                "ticker": t,
                "date": s.index.date,
                "open": s.values,
                "high": s.values,
                "low": s.values,
                "close": s.values,
                "adj_close": s.values,
                "volume": 1000,
                "source": "fake",
            }
        )
        for t, s in series.items()
    ]
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_prices(pd.concat(frames, ignore_index=True))
        for ticker, currency, kind in [
            *((t, "USD", "common_stock") for t in ("CHIPA.US", "CHIPB.US", "POWER.US")),
            ("LONDON.LSE", "GBX", "common_stock"),
            ("FUND.US", "USD", "etf"),
        ]:
            lake.con.execute(
                "INSERT OR REPLACE INTO instruments (id, name, currency, asset_class, security_type)"
                " VALUES (?, ?, ?, 'equity', ?)",
                [ticker, f"{ticker.split('.')[0].title()} Company", currency, kind],
            )
        lake.upsert_fund_holdings(
            pd.DataFrame(
                {
                    "fund": "FUND.US",
                    "holding": ["CHIPA.US", "HIDDEN.US"],
                    "as_of": LAST - timedelta(days=20),
                    "source": "fake",
                    "weight": [0.6, 0.4],
                    "sector": None,
                    "country": None,
                }
            ),
            known_at=datetime(2026, 3, 12),
        )
        lake.upsert_fx_rates(
            pd.DataFrame(
                {
                    "base_currency": "GBP",
                    "quote_currency": "USD",
                    "observation_date": DAYS.date,
                    "rate": 1.25 * np.cumprod(1 + _path(7, 0.004)),
                    "source": "fake",
                }
            )
        )


def _book(settings, user_id: str, name: str, cash: float, positions: dict[str, float]) -> str:
    with SqliteState(settings.state.path) as state:
        scope = Scope(user_id=user_id, role=Role.TRADER)
        pid = PortfolioRepository(state).create(scope, name=name, kind="simulated").id
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES ('2026-03-31T21:00:00+00:00', '2026-03-31', ?, ?, 1.0,"
            " ?, 'tick')",
            [cash, json.dumps(positions), pid],
        )
    return pid


@pytest.fixture
def ask(client, people):
    """Ask as a person, on the last day of the made-up prices."""

    def send(who: str = "alice", status: int = 200, **body) -> dict:
        payload = {"as_of": LAST.isoformat(), **body}
        res = client.post(ROUTE, json=payload, headers=people[who]["headers"])
        assert res.status_code == status, res.text
        return res.json()

    return send


@pytest.fixture
def alice_book(settings, market, people) -> str:
    return _book(
        settings,
        people["alice"]["id"],
        "Alice main",
        2_000.0,
        {"CHIPA.US": 20, "CHIPB.US": 20, "POWER.US": 30, "LONDON.LSE": 10, "FRESH.US": 5},
    )


def test_a_portfolio_says_who_carries_the_risk(ask, alice_book):
    body = ask(portfolio_id=alice_book)
    assert body["portfolio_id"] == alice_book and body["currency"] == "USD"
    rows = {r["ticker"]: r for r in body["holdings"]}
    assert set(rows) == {"CHIPA.US", "CHIPB.US", "POWER.US", "LONDON.LSE"}
    assert sum(r["risk_share"] for r in rows.values()) == pytest.approx(1.0)
    assert sum(r["value"] for r in rows.values()) < body["total_value"]
    chips = body["groups"][0]
    assert set(chips["tickers"]) == {"CHIPA.US", "CHIPB.US"}
    assert chips["risk_share"] > chips["money_share"]
    assert rows["CHIPA.US"]["closest"] == "CHIPB.US"
    assert 1.0 < body["whole"]["independent_bets"] < 4.0
    assert body["whole"]["largest"] in {"CHIPA.US", "CHIPB.US"}
    # the dates and the number of shared days come with the figures
    assert body["last_day"] == LAST.isoformat() == body["data_as_of"]
    assert body["shared_days"] > 200 and body["first_day"] >= body["start"]
    assert body["stale_day"] is None  # asked for this day on purpose


def test_too_little_history_gives_no_number_and_says_why(ask, alice_book):
    body = ask(portfolio_id=alice_book)
    out = {o["ticker"]: o for o in body["left_out"]}
    assert set(out) == {"FRESH.US"}
    fresh = out["FRESH.US"]
    assert (fresh["reason"], fresh["days"], fresh["needed"]) == ("short_history", 14, 40)
    assert fresh["money_share"] > 0
    assert body["whole"]["measured_share"] < 1.0


def test_pence_and_pounds_are_converted_with_the_rate_of_each_day(ask, alice_book, settings):
    body = ask(portfolio_id=alice_book)
    assert body["converted"] == ["GBP"]
    london = next(r for r in body["holdings"] if r["ticker"] == "LONDON.LSE")
    assert london["value"] < 5_000  # ten shares near 1 pound each, never 100
    local = float(np.std(MOVES["LONDON.LSE"][-250:], ddof=1)) * 252**0.5
    assert london["yearly_swing"] > local  # the pound's own moves are in it


def test_a_holding_counts_in_the_portfolios_currency_once(ask, alice_book, settings):
    """Pence become pounds and pounds become dollars, each one time only."""
    with DuckDBLake(settings.lake.path) as lake:
        pence = lake.con.execute(
            "SELECT close FROM prices WHERE ticker = 'LONDON.LSE' ORDER BY date DESC LIMIT 1"
        ).fetchone()[0]
        rate = lake.con.execute(
            "SELECT rate FROM fx_rates WHERE base_currency = 'GBP'"
            " ORDER BY observation_date DESC LIMIT 1"
        ).fetchone()[0]
    london = next(
        r for r in ask(portfolio_id=alice_book)["holdings"] if r["ticker"] == "LONDON.LSE"
    )
    assert london["value"] == pytest.approx(10 * pence / 100 * rate)


def test_rates_that_start_too_late_are_the_reason_not_the_price(ask, alice_book, settings):
    """A year of London prices and two weeks of pound rates: what is missing
    is the rate, so the page must not say the share listed late."""
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "DELETE FROM fx_rates WHERE observation_date < ?", [LAST - timedelta(days=14)]
        )
    out = {o["ticker"]: o for o in ask(portfolio_id=alice_book)["left_out"]}
    london = out["LONDON.LSE"]
    assert (london["reason"], london["currency"]) == ("no_rate", "GBP")
    assert 0 < london["days"] < 14
    # a name that really is new keeps its own reason
    assert out["FRESH.US"]["reason"] == "short_history" and out["FRESH.US"]["currency"] is None


def test_a_name_with_no_stored_currency_is_named(ask, market):
    names = [{"ticker": "CHIPA.US"}, {"ticker": "FUND.US"}]
    assert ask(source="list", names=names)["currency_assumed"] == []
    names = [{"ticker": "CHIPA.US"}, {"ticker": "BARE.US"}]
    body = ask(source="list", names=names)
    assert body["currency"] == "USD" and body["currency_assumed"] == ["BARE.US"]


def test_the_pairs_carry_their_range_and_fill_the_grid(ask, alice_book):
    body = ask(portfolio_id=alice_book)
    assert sorted(body["order"]) == ["CHIPA.US", "CHIPB.US", "LONDON.LSE", "POWER.US"]
    assert len(body["pairs"]) == 6
    top = body["closest"][0]
    assert {top["a"], top["b"]} == {"CHIPA.US", "CHIPB.US"}
    assert top["low"] < top["alike"] < top["high"]
    assert body["farthest"][0]["alike"] <= body["closest"][-1]["alike"]
    assert ask(portfolio_id=alice_book, pairs=False)["pairs"] == []


def test_a_period_and_a_first_day_narrow_the_days(ask, alice_book):
    short = ask(portfolio_id=alice_book, period="3m")
    assert 55 < short["shared_days"] < 70
    own = ask(portfolio_id=alice_book, start="2025-12-01")
    assert own["first_day"] == "2025-12-01"
    ask(portfolio_id=alice_book, start="2026-03-31", status=422)
    ask(portfolio_id=alice_book, as_of="2999-01-01", status=422)


def test_a_fund_is_looked_through(ask, settings, market, people):
    pid = _book(settings, people["alice"]["id"], "Funds", 0.0, {"FUND.US": 50, "CHIPB.US": 10})
    body = ask(portfolio_id=pid)
    fund = body["funds"][0]
    assert (fund["fund"], fund["stale"]) == ("FUND.US", False)
    assert fund["listed"] == pytest.approx(1.0)
    assert fund["measured"] == pytest.approx(0.6)  # HIDDEN.US has no prices here
    lines = {(c["kind"], c["ticker"]): c for c in body["companies"]}
    assert set(lines) == {
        ("company", "CHIPA.US"),
        ("company", "CHIPB.US"),
        ("rest_of_fund", "FUND.US"),
    }
    assert lines[("company", "CHIPA.US")]["funds"] == ["FUND.US"]
    assert lines[("company", "CHIPA.US")]["name"] == "Chipa Company"
    assert sum(c["risk_share"] for c in body["companies"]) == pytest.approx(1.0)
    pair = next(p for p in body["pairs"] if "FUND.US" in (p["a"], p["b"]))
    assert pair["same_companies"] == 0.0  # it does not own CHIPB
    # before the list was known there is nothing to look through (P12)
    before = ask(portfolio_id=pid, as_of="2026-03-05")
    assert before["companies"] == [] and before["funds_without_list"] == ["FUND.US"]


def test_a_basket_shows_before_and_after(ask, settings, market, people):
    pid = _book(settings, people["alice"]["id"], "Chips", 3_000.0, {"CHIPA.US": 40})
    body = ask(
        portfolio_id=pid,
        basket=[{"ticker": "power.us", "amount": 2_000}, {"ticker": "CHIPB.US", "amount": 500}],
    )
    basket = body["basket"]
    assert basket["cost"] == 2_500 and basket["cash_after"] == pytest.approx(500)
    assert basket["new_money"] == 0
    assert basket["before"]["independent_bets"] == pytest.approx(1.0)
    assert basket["after"]["independent_bets"] > 1.1
    rows = {r["ticker"]: r for r in basket["rows"]}
    assert rows["CHIPB.US"]["closest"] == "CHIPA.US"
    assert rows["CHIPA.US"]["risk_before"] == pytest.approx(1.0)
    assert rows["CHIPA.US"]["risk_after"] < 1.0
    assert rows["POWER.US"]["risk_before"] is None and rows["POWER.US"]["amount"] == 2_000
    assert sum(r["risk_after"] for r in rows.values()) == pytest.approx(1.0)
    # the portfolio's own figures do not count what it does not hold
    assert [r["ticker"] for r in body["holdings"]] == ["CHIPA.US"]
    more = ask(portfolio_id=pid, basket=[{"ticker": "POWER.US", "amount": 5_000}])["basket"]
    assert more["new_money"] == pytest.approx(2_000) and more["cash_after"] == 0


def test_a_basket_says_what_your_funds_already_hold_of_it(ask, settings, market, people):
    """Buying a company a fund already holds adds to money that is in it."""
    pid = _book(settings, people["alice"]["id"], "Fund", 3_000.0, {"FUND.US": 50, "POWER.US": 5})
    asked = {"portfolio_id": pid, "basket": [{"ticker": "CHIPA.US", "amount": 500}]}
    body = ask(**asked)
    fund = next(r for r in body["holdings"] if r["ticker"] == "FUND.US")
    row = next(r for r in body["basket"]["rows"] if r["ticker"] == "CHIPA.US")
    assert row["in_funds"] == pytest.approx(0.6 * fund["money_share"])
    assert row["through"] == ["FUND.US"]
    assert row["closest"] == "FUND.US" and row["same_companies"] == pytest.approx(0.6)
    # a name you hold and do not buy has nothing to say about it
    assert next(r for r in body["basket"]["rows"] if r["ticker"] == "POWER.US")["through"] == []
    # before the list was known nothing is claimed (P12)
    early = ask(**asked, as_of="2026-03-05")["basket"]["rows"]
    row = next(r for r in early if r["ticker"] == "CHIPA.US")
    assert row["in_funds"] is None and row["through"] == [] and row["same_companies"] is None


def test_a_basket_name_nobody_can_measure_gives_no_after(ask, alice_book):
    basket = ask(
        portfolio_id=alice_book,
        basket=[{"ticker": "POWER.US", "amount": 100}, {"ticker": "NOBODY.US", "amount": 100}],
    )["basket"]
    assert basket["after"] is None and basket["rows"] == []
    assert basket["unmeasured"] == ["NOBODY.US"]
    assert basket["before"]["independent_bets"] is not None


def test_a_list_counts_the_same_money_or_the_given_amounts(ask, market):
    names = [{"ticker": t} for t in ("CHIPA.US", "POWER.US", "NOBODY.US")]
    body = ask(source="list", names=names)
    assert body["equal_money"] and body["total_value"] is None and body["cash"] is None
    assert [r["money_share"] for r in body["holdings"]] == [0.5, 0.5]
    assert all(r["value"] is None for r in body["holdings"])
    assert [(o["ticker"], o["reason"]) for o in body["left_out"]] == [("NOBODY.US", "no_prices")]
    body = ask(
        source="list",
        names=[{"ticker": "CHIPA.US", "amount": 100}, {"ticker": "POWER.US", "amount": 900}],
    )
    assert body["total_value"] == 1_000
    assert {r["ticker"]: r["money_share"] for r in body["holdings"]} == {
        "CHIPA.US": 0.1,
        "POWER.US": 0.9,
    }


def test_an_amount_in_another_currency_is_refused(ask, alice_book):
    """500 euros must never be read as 500 dollars."""
    line = {"ticker": "POWER.US", "amount": 500}
    ask(portfolio_id=alice_book, basket=[{**line, "currency": "EUR"}], status=422)
    ask(source="list", names=[{**line, "currency": "EUR"}], status=422)
    basket = ask(portfolio_id=alice_book, basket=[{**line, "currency": "usd"}])["basket"]
    assert basket["currency"] == "USD" and basket["cost"] == 500
    assert {r["currency"] for r in basket["rows"]} == {"USD"}


def test_a_list_is_told_in_the_currency_its_names_share(ask, market):
    london = ask(source="list", names=[{"ticker": "LONDON.LSE"}])
    assert london["currency"] == "GBP" and london["converted"] == []
    mixed = ask(source="list", names=[{"ticker": "LONDON.LSE"}, {"ticker": "CHIPA.US"}])
    assert mixed["currency"] == "USD" and mixed["converted"] == ["GBP"]
    euro = ask(source="list", currency="eur", names=[{"ticker": "CHIPA.US"}])
    assert euro["currency"] == "EUR"
    assert [(o["reason"], o["currency"]) for o in euro["left_out"]] == [("no_rate", "USD")]


def test_markets_that_close_hours_apart_are_named(ask, market):
    london = [{"ticker": "LONDON.LSE"}, {"ticker": "CHIPA.US"}]
    assert ask(source="list", names=london)["different_hours"] is True
    alone = [{"ticker": "CHIPB.US"}, {"ticker": "CHIPA.US"}]
    assert ask(source="list", names=alone)["different_hours"] is False


def test_a_long_watchlist_says_how_many_names_it_did_not_read(ask, client, people, market):
    names = ["CHIPA.US", "CHIPB.US", *(f"MORE{i}.US" for i in range(MAX_NAMES))]
    made = client.post(
        "/api/watchlists",
        json={"name": "Long", "tickers": names},
        headers=people["alice"]["headers"],
    )
    assert made.status_code in (200, 201), made.text
    body = ask(source="watchlist", watchlist_id=made.json()["id"])
    assert body["names_left"] == 2
    assert len(body["holdings"]) + len(body["left_out"]) == MAX_NAMES


def test_a_watchlist_is_read_by_its_owner_only(ask, client, people, market):
    made = client.post(
        "/api/watchlists",
        json={"name": "Chips", "tickers": ["CHIPA.US", "CHIPB.US"]},
        headers=people["alice"]["headers"],
    ).json()
    body = ask(source="watchlist", watchlist_id=made["id"])
    assert body["title"] == "Chips" and body["watchlist_id"] == made["id"]
    assert body["closest"][0]["alike"] > 0.8
    ask("bob", source="watchlist", watchlist_id=made["id"], status=404)


@pytest.mark.parametrize("who", ["bob", "vic", "ada"])
def test_other_peoples_portfolios_are_not_found(client, people, alice_book, who):
    res = client.post(ROUTE, json={"portfolio_id": alice_book}, headers=people[who]["headers"])
    assert res.status_code == 404 and "CHIPA" not in res.text


def test_it_needs_a_credential(client, alice_book):
    assert client.post(ROUTE, json={}).status_code == 401


def test_an_empty_portfolio_has_nothing_to_measure(ask, settings, people, market):
    pid = _book(settings, people["bob"]["id"], "Empty", 100.0, {})
    body = ask("bob", portfolio_id=pid)
    assert body["holdings"] == [] and body["whole"]["independent_bets"] is None
    assert body["shared_days"] == 0 and body["first_day"] is None


def test_an_old_last_price_is_named(client, people, alice_book):
    today = datetime.now(UTC).date()
    body = client.post(
        ROUTE,
        json={"portfolio_id": alice_book, "period": "5y"},
        headers=people["alice"]["headers"],
    ).json()
    assert body["as_of"] == today.isoformat()
    assert body["stale_day"] == LAST.isoformat()


@pytest.mark.parametrize(
    "bad",
    [
        {"source": "list"},
        {"source": "watchlist"},
        {"names": [{"ticker": "CHIPA.US"}]},
        {"source": "list", "names": [{"ticker": "CHIPA.US"}, {"ticker": "chipa.us"}]},
        {"source": "list", "names": [{"ticker": "A.US", "amount": 5}, {"ticker": "B.US"}]},
        {"source": "list", "names": [{"ticker": "A.US"}], "basket": [{"ticker": "B", "amount": 1}]},
        {"basket": [{"ticker": "B.US", "amount": -5}]},
        {"names": [{"ticker": "../etc"}], "source": "list"},
        {"period": "9y"},
    ],
)
def test_a_question_that_makes_no_sense_is_refused(ask, bad):
    ask(status=422, **bad)
