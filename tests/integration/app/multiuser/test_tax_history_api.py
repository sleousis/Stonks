"""A closed year's tax files stay as they were made (REQ-BOOKS-AUD-3,
REQ-BOOKS-INT-4, REQ-BOOKS-FX-8), a settings change shows the sales it
computes anew first (REQ-BOOKS-TAX-24), Cyprus taxes crypto apart
(REQ-BOOKS-TAX-18) and dividends name their source country
(REQ-BOOKS-TAX-20)."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.backtest.corporate_actions import CorporateActionRecord
from stonks.core.corporate_actions import Dividend, Split
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.production.corporate_actions import CorporateActionPlan, PlannedAction, record_plan
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState


def _rows(text: str) -> list[dict[str, str]]:
    return list(
        csv.DictReader(line for line in io.StringIO(text) if not line.startswith(("#", '"#')))
    )


def _notes(text: str) -> str:
    return "\n".join(r[0] for r in csv.reader(io.StringIO(text)) if r and r[0].startswith("#"))


def _rate(settings, day: str, rate: float, known_at: datetime | None = None) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": "EUR",
                        "quote_currency": "USD",
                        "observation_date": date.fromisoformat(day),
                        "rate": rate,
                        "source": "fake",
                    }
                ]
            ),
            known_at=known_at,
        )


def _profiles(settings, *rows: TickerProfile) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate()
        lake.upsert_instrument_profile(_rows_to_df(list(rows)))


def _fill(state, pid: str, cid: str, ticker: str, side: str, qty: float, price: float, at: str):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id) VALUES (?, ?, ?, ?, 'market', 'filled', ?, ?, ?)",
        [cid, ticker, side, qty, at, at, pid],
    )
    return state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, ?, ?, ?, 0, ?, ?)",
        [cid, ticker, qty, price, at, pid],
    ).lastrowid


def _action(state, pid: str, ticker: str, day: str, kind: str, value: float, *, net=0.0, at=None):
    after = 10 * value if kind == "split" else 10
    state.execute(
        "INSERT INTO corporate_action_ledger (portfolio_id, ticker, ex_date, kind, value,"
        " quantity_before, quantity_after, cash_delta, applied_at) VALUES (?, ?, ?, ?, ?, 10, ?,"
        " ?, ?)",
        [pid, ticker, day, kind, value, after, net, at or f"{day}T21:00:00+00:00"],
    )


@pytest.fixture
def book(settings, people) -> dict:
    """Alice's EUR portfolio: SAP.XETRA (EUR) and UP.US (USD) bought and
    sold in 2025, with a EUR/USD rate on each trade day."""
    _profiles(
        settings,
        TickerProfile(
            id="UP.US", name="Up", asset_class="equity", currency="USD", isin="US0000000001"
        ),
        TickerProfile(id="BTC-USD.CC", name="Bitcoin", asset_class="crypto", currency="USD"),
    )
    for day, rate in (("2025-01-02", 1.0), ("2025-02-03", 1.0), ("2025-06-02", 1.25)):
        _rate(settings, day, rate, datetime(2025, 12, 1, tzinfo=UTC))
    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(Scope(user_id=people["alice"]["id"], role=Role.TRADER), name="History")
            .id
        )
        state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = ?", [pid])
        ids = {
            "b1": _fill(state, pid, "b1", "UP.US", "buy", 10, 100.0, "2025-01-02T15:00:00+00:00"),
            "b2": _fill(state, pid, "b2", "UP.US", "buy", 10, 120.0, "2025-02-03T15:00:00+00:00"),
            "s1": _fill(state, pid, "s1", "UP.US", "sell", 10, 130.0, "2025-06-02T15:00:00+00:00"),
        }
    return {"pid": pid, "fills": ids, "q": {"portfolio_id": pid}}


def _gains(client, people, book, year: int = 2025) -> str:
    got = client.get(
        "/api/tax/exports/gains", params=book["q"] | {"year": year}, headers=people["alice"]["headers"]
    )  # fmt: skip
    assert got.status_code == 200, got.text
    return got.text


def test_a_revised_rate_changes_no_closed_year_until_a_rebuild(client, people, book, settings):
    alice = people["alice"]["headers"]
    first = _gains(client, people, book)
    # 1300 USD at 1.25, less 1000 USD at 1.0
    assert _rows(first)[0]["gain_base"] == "40.00"
    assert "base currency EUR" in _notes(first) and "as Stonks knew them on" in _notes(first)

    _rate(settings, "2025-06-02", 1.3)
    assert _gains(client, people, book) == first
    year = client.get("/api/tax/year", params=book["q"] | {"year": 2025}, headers=alice).json()
    assert year["short_term_gain"] == pytest.approx(40.0)
    assert year["data_known_at"]

    done = client.post("/api/tax/year/rebuild", params=book["q"] | {"year": 2025}, headers=alice)
    assert done.status_code == 200, done.text
    again = _gains(client, people, book)
    assert _rows(again)[0]["gain_base"] == "0.00"
    assert "Rebuilt on" in _notes(again)

    # the first file is still there, byte for byte, with its settings
    files = client.get("/api/tax/files", params=book["q"], headers=alice).json()
    assert files["total"] == 2
    old = files["items"][-1]
    assert (old["name"], old["jurisdiction"], old["base_currency"], old["lot_method"]) == (
        "gains-2025.csv",
        "us",
        "EUR",
        "fifo",
    )
    kept = client.get(f"/api/tax/files/{old['id']}", params=book["q"], headers=alice)
    assert kept.content.decode() == first
    bob = people["bob"]["headers"]
    assert (
        client.get(f"/api/tax/files/{old['id']}", params=book["q"], headers=bob).status_code == 404
    )
    other = client.get(f"/api/tax/files/{old['id']}", headers=bob)
    assert other.status_code == 404


def test_a_late_split_waits_for_the_rebuild_which_names_it(client, people, book, settings):
    alice = people["alice"]["headers"]
    q = book["q"] | {"year": 2025}
    with SqliteState(settings.state.path) as state:
        # in time: the first file has it, so no rebuild ever names it
        _action(state, book["pid"], "UP.US", "2025-03-03", "split", 4.0)
    _gains(client, people, book)
    data = client.get("/api/tax/year/data", params=q, headers=alice).json()
    assert data["closed"] is True and data["data_known_at"] and data["new_actions"] == []

    now = datetime.now(UTC).isoformat()
    with SqliteState(settings.state.path) as state:
        _action(state, book["pid"], "UP.US", "2025-04-03", "split", 2.0, at=now)
        _action(state, book["pid"], "OLD.US", "2024-04-03", "split", 3.0, at=now)
        _action(state, book["pid"], "OLD.US", "2024-04-04", "dividend", 1.0, at=now)
        _action(state, book["pid"], "UP.US", "2026-01-03", "split", 2.0, at=now)
    data = client.get("/api/tax/year/data", params=q, headers=alice).json()
    # an earlier split rescales lots sold in the year, an earlier dividend does not count
    assert [(a["ticker"], a["kind"], a["ex_date"]) for a in data["new_actions"]] == [
        ("OLD.US", "split", "2024-04-03"),
        ("UP.US", "split", "2025-04-03"),
    ]
    before = _gains(client, people, book)
    rebuilt = client.post("/api/tax/year/rebuild", params=q, headers=alice)
    assert rebuilt.status_code == 200 and rebuilt.json()["new_actions"] == []
    after = _gains(client, people, book)
    assert "UP.US split 2 for 1 on 2025-04-03" in _notes(after)
    assert _rows(after) != _rows(before)
    assert "split" not in _notes(before) and "2025-03-03" not in _notes(after)
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT details_json FROM audit_log WHERE action = 'tax_year.rebuild'")
    assert len(rows) == 1 and "2025-04-03" in rows[0]["details_json"]


def test_rebuild_rules(client, people, book):
    alice, vic, bob = (people[n]["headers"] for n in ("alice", "vic", "bob"))
    now = datetime.now(UTC).year

    def rebuild(year: int, headers) -> int:
        return client.post(
            "/api/tax/year/rebuild", params=book["q"] | {"year": year}, headers=headers
        ).status_code

    assert rebuild(2025, alice) == 409  # no file yet
    _gains(client, people, book)
    assert rebuild(now, alice) == 409  # still running
    assert rebuild(2025, vic) == 403
    assert rebuild(2025, bob) == 404


def test_the_running_year_uses_the_newest_data(client, people, book, settings):
    year = datetime.now(UTC).year
    with SqliteState(settings.state.path) as state:
        _fill(state, book["pid"], "s2", "UP.US", "sell", 5, 130.0, f"{year}-01-05T15:00:00+00:00")
    _rate(settings, f"{year}-01-05", 1.25)
    first = _gains(client, people, book, year)
    _rate(settings, f"{year}-01-05", 1.3)
    assert _rows(_gains(client, people, book, year)) != _rows(first)
    assert "newest Stonks had" in _notes(first)


def test_the_pack_and_the_single_files_are_the_same(client, people, book):
    alice = people["alice"]["headers"]
    pack = client.get(
        "/api/tax/exports/pack", params=book["q"] | {"year": 2025}, headers=alice
    ).content
    with zipfile.ZipFile(io.BytesIO(pack)) as z:
        gains = z.read("gains-2025.csv").decode("utf-8-sig")
    assert _rows(gains) == _rows(_gains(client, people, book))
    files = client.get("/api/tax/files", params=book["q"] | {"year": 2025}, headers=alice).json()
    assert {f["kind"] for f in files["items"]} == {
        "gains",
        "dividends",
        "open_lots",
        "fees",
        "interest",
    }
    assert files["total"] == 5


def test_a_settings_change_lists_the_sales_it_computes_anew(client, people, book):
    alice = people["alice"]["headers"]
    put = client.put(
        "/api/tax/lots/picks",
        params=book["q"],
        json={
            "sell_fill_id": book["fills"]["s1"],
            "picks": [{"buy_fill_id": book["fills"]["b2"], "quantity": 10}],
        },
        headers=alice,
    )
    assert put.status_code == 200, put.text

    def preview(headers=alice, **change):
        return client.get("/api/tax/settings/preview", params=book["q"] | change, headers=headers)

    got = preview(lot_method="specific")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["changed"] == 1
    sale = body["sales"][0]
    assert (sale["ticker"], sale["day"], sale["quantity"]) == ("UP.US", "2025-06-02", 10)
    assert sale["before"]["gain"] == pytest.approx(40.0)
    assert sale["after"]["gain"] == pytest.approx(-160.0)
    assert [(y["year"], y["sales"]) for y in body["years"]] == [(2025, 1)]
    assert body["years"][0]["before_tax"] > 0 and body["years"][0]["after_tax"] == 0
    # nothing was saved
    saved = client.get("/api/tax/settings", params=book["q"], headers=alice).json()
    assert saved["lot_method"] == "fifo"
    assert preview(lot_method="fifo").json()["changed"] == 0
    assert preview(people["vic"]["headers"], lot_method="fifo").status_code == 403
    assert preview(people["bob"]["headers"], lot_method="fifo").status_code == 404
    assert preview(base_currency="USD").json()["after_currency"] == "USD"


def test_cyprus_crypto_is_a_total_of_its_own(client, people, book, settings):
    alice = people["alice"]["headers"]
    with SqliteState(settings.state.path) as state:
        pid = book["pid"]
        state.execute("UPDATE portfolios SET base_currency = 'USD' WHERE id = ?", [pid])
        _fill(state, pid, "c1", "BTC-USD.CC", "buy", 1, 1000.0, "2025-03-03T15:00:00+00:00")
        _fill(state, pid, "c2", "BTC-USD.CC", "sell", 0.5, 1500.0, "2025-07-03T15:00:00+00:00")
        _fill(state, pid, "c3", "BTC-USD.CC", "sell", 0.5, 2000.0, "2026-01-05T15:00:00+00:00")
    client.put("/api/tax/settings", params=book["q"], json={"jurisdiction": "cy"}, headers=alice)

    def year(y: int) -> dict:
        return client.get("/api/tax/year", params=book["q"] | {"year": y}, headers=alice).json()

    got = year(2026)
    assert got["crypto_rate"] == 0.08 and got["crypto_disposals"] == 1
    assert got["crypto_gain"] == pytest.approx(500.0)
    assert got["crypto_tax"] == pytest.approx(40.0)
    assert got["estimated_tax"] == 0 and got["short_term_gain"] == 0 and got["disposals"] == 0
    old = year(2025)
    assert old["crypto_rate"] is None and old["crypto_tax"] == 0
    text = _gains(client, people, book, 2026)
    assert _rows(text)[0]["asset_class"] == "crypto"
    assert "taxed apart at 8.0%: gain 500.00 USD, estimated tax 40.00 USD" in _notes(text)


def test_dividends_name_their_source_country(client, people, book, settings):
    alice = people["alice"]["headers"]
    _profiles(
        settings,
        TickerProfile(
            id="ADR.US",
            name="Receipt",
            asset_class="equity",
            currency="USD",
            isin="US0000000002",
            security_type="adr",
            address_country="Denmark",
        ),
        TickerProfile(id="WHO.US", name="Who", asset_class="equity", currency="USD"),
    )
    with SqliteState(settings.state.path) as state:
        for ticker, net in (("UP.US", 8.5), ("ADR.US", 7.3), ("WHO.US", 10.0)):
            _action(state, book["pid"], ticker, "2025-02-10", "dividend", 1.0, net=net)
    q = book["q"] | {"year": 2025}
    text = client.get("/api/tax/exports/dividends", params=q, headers=alice).text
    assert {r["ticker"]: r["source_country"] for r in _rows(text)} == {
        "UP.US": "US",
        "ADR.US": "DK",
        "WHO.US": "",
    }
    assert "in EUR: DK 2.70, US 1.50, country not known 0.00" in _notes(text)
    view = client.get("/api/tax/dividends", params=q, headers=alice).json()
    assert [(c["country"], round(c["withholding"], 2)) for c in view["countries"]] == [
        ("DK", 2.7),
        ("US", 1.5),
        (None, 0.0),
    ]


def test_the_rest_of_a_dividend_waits_for_the_rebuild(client, people, book, settings):
    """A split that arrives after the dividend it came before pays the rest
    of that dividend. A file made before still says what was paid then."""
    alice = people["alice"]["headers"]
    q = book["q"] | {"year": 2025}
    with SqliteState(settings.state.path) as state:
        _action(state, book["pid"], "UP.US", "2025-02-10", "dividend", 0.5, net=5.0)

    def filed() -> list[tuple[float, float]]:
        text = client.get("/api/tax/exports/dividends", params=q, headers=alice).text
        return [(float(r["quantity"]), float(r["net"])) for r in _rows(text)]

    assert filed() == [(10.0, 5.0)]
    late = Split("UP.US", date(2025, 2, 5), 2.0)
    paid = Dividend("UP.US", date(2025, 2, 10), 0.5)
    for more in (10.0, 20.0):  # two late splits, on two nights
        due = PlannedAction(paid, 2 * more, paid_on=more)
        rest = CorporateActionRecord(
            datetime(2025, 2, 10), "UP.US", "dividend", 0.5, 2 * more, 2 * more, more * 0.5
        )
        with SqliteState(settings.state.path) as state:
            record_plan(
                state,
                CorporateActionPlan(due=[PlannedAction(late, 0.0), due]),
                [rest],
                portfolio_id=book["pid"],
                tick_id="t",
                as_of=date(2025, 3, 3),
                now=datetime.now(UTC).isoformat(),
            )
        assert filed() == [(10.0, 5.0)]

    assert client.post("/api/tax/year/rebuild", params=q, headers=alice).status_code == 200
    assert filed() == [(40.0, 20.0)]


def test_an_old_rate_is_named_on_its_row(client, people, book, settings):
    """REQ-BOOKS-FX-9: 2025-02-10 converts at the rate of 3 February (5
    business days), 2025-02-11 is past the limit."""
    alice = people["alice"]["headers"]
    with SqliteState(settings.state.path) as state:
        for day in ("2025-02-10", "2025-02-11"):
            _action(state, book["pid"], "UP.US", day, "dividend", 1.0, net=8.5)
    q = book["q"] | {"year": 2025}
    text = client.get("/api/tax/exports/dividends", params=q, headers=alice).text
    assert [r["stale_rate"] for r in _rows(text)] == ["", "USD to EUR rate of 2025-02-03"]
    assert "1 row uses an FX rate more than 5 business days older" in _notes(text)
    rate = client.get(
        "/api/fx/rate", params={"base": "EUR", "quote": "USD", "day": "2025-02-11"}, headers=alice
    ).json()
    assert rate["stale"] is True and rate["rate_day"] == "2025-02-03"
