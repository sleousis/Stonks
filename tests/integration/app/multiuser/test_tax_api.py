"""Tax routes (roadmap 20.5) through the API: settings, specific-lot picks
and the yearly CSV exports, each scoped to the caller's own portfolios."""

from __future__ import annotations

import csv
import io
import json
import zipfile

import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState


def _rows(text: str) -> list[dict[str, str]]:
    """The table under the ``#`` note rows of a tax file."""
    return list(csv.DictReader(line for line in io.StringIO(text) if not _is_note(line)))


def _notes(text: str) -> list[str]:
    return [row[0] for row in csv.reader(io.StringIO(text)) if row and row[0].startswith("#")]


def _is_note(line: str) -> bool:
    return line.startswith(("#", '"#'))


@pytest.fixture
def book(settings, people) -> dict:
    """Alice's portfolio with two buys and a loss sale of UP.US in 2025,
    a repurchase inside 30 days, and a 2025 dividend."""
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(Scope(user_id=alice["id"], role=Role.TRADER), name="TaxBook")
            .id
        )
        fills = [
            ("o1", "buy", 10, 100.0, "2025-01-02T15:00:00+00:00"),
            ("o2", "buy", 10, 120.0, "2025-02-03T15:00:00+00:00"),
            ("o3", "sell", 12, 90.0, "2025-03-03T15:00:00+00:00"),
            ("o4", "buy", 2, 95.0, "2025-03-20T15:00:00+00:00"),
        ]
        ids = {}
        for cid, side, qty, price, at in fills:
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id) VALUES (?, 'UP.US', ?, ?, 'market',"
                " 'filled', ?, ?, ?)",
                [cid, side, qty, at, at, pid],
            )
            ids[cid] = state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, 'UP.US', ?, ?, 0, ?, ?)",
                [cid, qty, price, at, pid],
            ).lastrowid
        state.execute(
            "INSERT INTO corporate_action_ledger (portfolio_id, ticker, ex_date, kind, value,"
            " quantity_before, quantity_after, cash_delta, applied_at) VALUES"
            " (?, 'UP.US', '2025-02-10', 'dividend', 1.0, 20, 20, 17.0, '2025-02-10')",
            [pid],
        )
    return {"pid": pid, "fills": ids}


def test_settings_default_update_and_audit(client, people, book, settings):
    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    got = client.get("/api/tax/settings", params=q, headers=alice)
    assert got.status_code == 200, got.text
    texts = {"coverage", "supported", "notice"}  # checked in test_tax_views_carry_...
    view = {k: v for k, v in got.json().items() if k not in texts}
    assert set(got.json()) >= texts
    assert view | {"updated_at": None} == {
        "portfolio_id": book["pid"],
        "base_currency": "USD",
        "jurisdiction": "us",
        "lot_method": "fifo",
        "wash_sales": True,
        "domicile": "non_domiciled",
        "updated_at": None,
        "locked": False,
        "exemption": None,
        "adviser_note": None,
        "matching_rule": None,
    }
    put = client.put(
        "/api/tax/settings",
        params=q,
        json={"base_currency": "EUR", "jurisdiction": "eu"},
        headers=alice,
    )
    assert put.status_code == 200, put.text
    assert put.json()["base_currency"] == "EUR" and put.json()["jurisdiction"] == "eu"
    assert put.json()["lot_method"] == "fifo"
    bad = client.put("/api/tax/settings", params=q, json={"base_currency": "eur"}, headers=alice)
    assert bad.status_code == 422
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT actor, action FROM audit_log WHERE action = 'tax_settings.update'")
    assert [r["actor"] for r in rows] == [f"user:{people['alice']['id']}"]


def test_live_account_facts_are_locked_while_real_money_trades(client, people, book, settings):
    """The jurisdiction and base currency are the account profile's too, so
    they are locked while the portfolio trades real money."""
    from stonks.production.live.stages import change_stage

    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    with SqliteState(settings.state.path) as state:
        for stage in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state, book["pid"], stage, actor="u", reason="r",
                gate_report={"target": stage, "passed": True},
            )  # fmt: skip
    view = client.get("/api/tax/settings", params=q, headers=alice)
    assert view.json()["locked"] is True
    for body in ({"jurisdiction": "eu"}, {"base_currency": "EUR"}):
        locked = client.put("/api/tax/settings", params=q, json=body, headers=alice)
        assert locked.status_code == 409, locked.text
    fine = client.put("/api/tax/settings", params=q, json={"lot_method": "specific"}, headers=alice)
    assert fine.status_code == 200, fine.text


def test_other_people_get_404_and_viewers_cannot_write(client, people, book):
    q = {"portfolio_id": book["pid"]}
    bob, vic, ada = (people[n]["headers"] for n in ("bob", "vic", "ada"))
    for headers in (bob, ada):
        assert client.get("/api/tax/settings", params=q, headers=headers).status_code == 404
        assert (
            client.get(
                "/api/tax/exports/gains", params=q | {"year": 2025}, headers=headers
            ).status_code
            == 404
        )
        assert (
            client.put(
                "/api/tax/settings", params=q, json={"wash_sales": False}, headers=headers
            ).status_code
            == 404
        )
    assert client.put("/api/tax/settings", params=q, json={}, headers=vic).status_code == 403
    assert (
        client.put(
            "/api/tax/lots/picks", params=q, json={"sell_fill_id": 1}, headers=vic
        ).status_code
        == 403
    )


def test_gains_csv_with_wash_sale(client, people, book):
    alice = people["alice"]["headers"]
    resp = client.get(
        "/api/tax/exports/gains",
        params={"portfolio_id": book["pid"], "year": 2025},
        headers=alice,
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers["content-disposition"]
    rows = _rows(resp.text)
    # FIFO: 10 from the first buy (loss 100), 2 from the second (loss 60)
    assert [(r["quantity"], r["cost_basis"]) for r in rows] == [("10", "1000.00"), ("2", "240.00")]
    # the 2-share repurchase disallows 2/10 of the first loss
    assert rows[0]["wash_sale_disallowed"] == "20.00"
    assert rows[0]["gain"] == "-80.00"
    empty = client.get(
        "/api/tax/exports/gains",
        params={"portfolio_id": book["pid"], "year": 2024},
        headers=alice,
    )
    assert _rows(empty.text) == []


def test_specific_lot_picks(client, people, book):
    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    f = book["fills"]
    client.put("/api/tax/settings", params=q, json={"lot_method": "specific"}, headers=alice)
    bad = client.put(
        "/api/tax/lots/picks",
        params=q,
        json={"sell_fill_id": f["o3"], "picks": [{"buy_fill_id": f["o4"], "quantity": 1}]},
        headers=alice,
    )
    assert bad.status_code == 422  # bought after the sell
    too_much = client.put(
        "/api/tax/lots/picks",
        params=q,
        json={"sell_fill_id": f["o3"], "picks": [{"buy_fill_id": f["o2"], "quantity": 11}]},
        headers=alice,
    )
    assert too_much.status_code == 422
    ok = client.put(
        "/api/tax/lots/picks",
        params=q,
        json={"sell_fill_id": f["o3"], "picks": [{"buy_fill_id": f["o2"], "quantity": 10}]},
        headers=alice,
    )
    assert ok.status_code == 200, ok.text
    assert [p["buy_fill_id"] for p in ok.json()] == [f["o2"]]
    listed = client.get("/api/tax/lots/picks", params=q, headers=alice).json()
    assert len(listed["items"]) == 1 and listed["total"] == 1
    rows = _rows(
        client.get("/api/tax/exports/gains", params=q | {"year": 2025}, headers=alice).text
    )
    assert [(r["open_fill_id"], r["quantity"]) for r in rows] == [
        (str(f["o2"]), "10"),
        (str(f["o1"]), "2"),
    ]
    bob = people["bob"]["headers"]
    assert client.get("/api/tax/lots/picks", params=q, headers=bob).status_code == 404


def test_dividends_csv(client, people, book):
    rows = _rows(
        client.get(
            "/api/tax/exports/dividends",
            params={"portfolio_id": book["pid"], "year": 2025},
            headers=people["alice"]["headers"],
        ).text
    )
    assert len(rows) == 1
    assert (rows[0]["gross"], rows[0]["withholding"], rows[0]["net"]) == (
        "20.00",
        "3.00",
        "17.00",
    )


def test_open_lots_csv(client, people, book):
    """FIFO leaves 8 of the second buy and the 2-share repurchase, which
    carries the disallowed wash sale loss (roadmap 13.12)."""
    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    f = book["fills"]
    early = client.get("/api/tax/exports/lots", params=q | {"as_of": "2025-09-30"}, headers=alice)
    assert early.status_code == 200, early.text
    assert early.headers["content-type"].startswith("text/csv")
    assert "tax-lots-" in early.headers["content-disposition"]
    rows = _rows(early.text)
    assert [(r["open_fill_id"], r["quantity"], r["cost_basis"]) for r in rows] == [
        (str(f["o2"]), "8", "960.00"),
        (str(f["o4"]), "2", "210.00"),
    ]
    assert rows[1]["wash_sale_adjustment"] == "20.00"
    assert all(r["holding_period"] == "short" and r["price"] == "" for r in rows)
    assert rows[0]["long_term_on"] == "2026-02-04"

    late = _rows(
        client.get("/api/tax/exports/lots", params=q | {"as_of": "2026-04-01"}, headers=alice).text
    )
    assert late[0]["holding_period"] == "long"
    assert late[0]["price"] == "200.000000"
    assert late[0]["price_date"] <= "2026-04-01" and rows[0]["price_date"] == ""
    assert late[0]["unrealized_gain"] == "640.00"
    before = _rows(
        client.get("/api/tax/exports/lots", params=q | {"as_of": "2025-01-31"}, headers=alice).text
    )
    assert [r["open_fill_id"] for r in before] == [str(f["o1"])]
    bob = people["bob"]["headers"]
    assert client.get("/api/tax/exports/lots", params=q, headers=bob).status_code == 404


def test_fx_rate_read(client, people, settings):
    lake = DuckDBLake(settings.lake.path)
    lake.upsert_fx_rates(
        pd.DataFrame(
            [
                {
                    "base_currency": "EUR",
                    "quote_currency": "USD",
                    "observation_date": pd.Timestamp("2025-01-02").date(),
                    "rate": 1.25,
                    "source": "fake",
                }
            ]
        )
    )
    lake.close()
    got = client.get(
        "/api/fx/rate",
        params={"base": "usd", "quote": "EUR", "day": "2025-03-01"},
        headers=people["vic"]["headers"],
    )
    assert got.status_code == 200, got.text
    assert got.json()["rate"] == pytest.approx(0.8)
    none = client.get(
        "/api/fx/rate", params={"base": "CHF", "quote": "USD"}, headers=people["vic"]["headers"]
    )
    assert none.json()["rate"] is None


def test_a_commission_in_another_currency_is_converted(client, people, book, settings):
    from stonks.ingest.pipeline import _rows_to_df
    from stonks.ingest.schemas import TickerProfile

    lake = DuckDBLake(settings.lake.path)
    lake.migrate()
    lake.upsert_instrument_profile(
        _rows_to_df([TickerProfile(id="EU.XETRA", name="Eu", asset_class="equity", currency="EUR")])
    )
    lake.upsert_fx_rates(
        pd.DataFrame(
            [
                {
                    "base_currency": "EUR",
                    "quote_currency": "USD",
                    "observation_date": pd.Timestamp("2025-01-02").date(),
                    "rate": 1.25,
                    "source": "fake",
                }
            ]
        )
    )
    lake.close()
    pid = book["pid"]
    with SqliteState(settings.state.path) as state:
        for cid, side, price, fee, fee_ccy, at in [
            ("e1", "buy", 100.0, 1.25, "USD", "2025-04-01T09:00:00+00:00"),
            ("e2", "sell", 110.0, 0.0, None, "2025-05-02T09:00:00+00:00"),
        ]:
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id) VALUES (?, 'EU.XETRA', ?, 10, 'market',"
                " 'filled', ?, ?, ?)",
                [cid, side, at, at, pid],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, fee_currency,"
                " filled_at, portfolio_id) VALUES (?, 'EU.XETRA', 10, ?, ?, ?, ?, ?)",
                [cid, price, fee, fee_ccy, at, pid],
            )
    rows = _rows(
        client.get(
            "/api/tax/exports/gains",
            params={"portfolio_id": pid, "year": 2025},
            headers=people["alice"]["headers"],
        ).text
    )
    [row] = [r for r in rows if r["ticker"] == "EU.XETRA"]
    # the 1.25 USD commission is 1.00 EUR at 1.25 USD per EUR
    assert (row["currency"], row["cost_basis"]) == ("EUR", "1001.00")


def test_the_year_estimate_says_when_a_rate_was_too_old(client, people, book, settings):
    """REQ-BOOKS-ST-3: the year's euro sale is converted at a January rate."""
    test_a_commission_in_another_currency_is_converted(client, people, book, settings)
    q = {"portfolio_id": book["pid"], "year": 2025}
    body = client.get("/api/tax/year", params=q, headers=people["alice"]["headers"]).json()
    assert body["fx_stale_day"] == "2025-01-02"
    dividends = client.get(
        "/api/tax/dividends", params=q, headers=people["alice"]["headers"]
    ).json()
    assert dividends["fx_stale_day"] is None  # the dividend is in the base currency


def test_trade_preview_and_year_estimate(client, people, book):
    alice = people["alice"]
    pid = book["pid"]
    r = client.get(
        "/api/tax/preview",
        params={"portfolio_id": pid, "ticker": "UP.US", "side": "sell", "quantity": 8,
                "price": 130.0},
        headers=alice["headers"],
    )  # fmt: skip
    assert r.status_code == 200, r.text
    got = r.json()
    assert [lot["open_fill_id"] for lot in got["lots"]] == [book["fills"]["o2"]]
    assert got["lots"][0]["holding_period"] == "long"
    assert got["proceeds"] == 8 * 130.0
    assert got["after_tax_proceeds"] == got["proceeds"] - got["estimated_tax"]
    assert got["rates"]["long_term"] > 0
    # REQ-BOOKS-X-12: your own price has no date, a stored close has its day
    assert got["price_as_of"] is None
    closed = client.get(
        "/api/tax/preview",
        params={"portfolio_id": pid, "ticker": "UP.US", "side": "sell", "quantity": 1},
        headers=alice["headers"],
    )
    assert closed.status_code == 200 and closed.json()["price_as_of"] is not None
    buy = client.get(
        "/api/tax/preview",
        params={"portfolio_id": pid, "ticker": "UP.US", "side": "buy", "quantity": 1,
                "price": 100.0},
        headers=alice["headers"],
    )  # fmt: skip
    assert buy.status_code == 200 and buy.json()["lots"] == []
    year = client.get(
        "/api/tax/year", params={"portfolio_id": pid, "year": 2025}, headers=alice["headers"]
    )
    assert year.status_code == 200, year.text
    y = year.json()
    assert y["year"] == 2025 and y["disposals"] == 2 and y["estimated_tax"] == 0.0
    assert y["short_term_gain"] < 0
    for who in ("bob",):
        r = client.get(
            "/api/tax/year", params={"portfolio_id": pid}, headers=people[who]["headers"]
        )
        assert r.status_code == 404


def test_option_gains_count_the_contract_multiplier(client, people, settings):
    """An option fill's price is per share of the deliverable; one contract
    moves the multiplier (100) times it. A contract bought at 2.00 and sold
    at 3.00 gains 100, not 1."""
    alice = people["alice"]
    contract = "UP.US:2025-06-20:C:100"
    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(Scope(user_id=alice["id"], role=Role.TRADER), name="OptionBook")
            .id
        )
        for cid, side, price, fee, at in (
            ("oo1", "buy", 2.0, 0.65, "2025-03-03T15:00:00+00:00"),
            ("oo2", "sell", 3.0, 0.65, "2025-04-01T15:00:00+00:00"),
        ):
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id) VALUES (?, ?, ?, 1, 'limit',"
                " 'filled', ?, ?, ?)",
                [cid, contract, side, at, at, pid],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, ?, 1, ?, ?, ?, ?)",
                [cid, contract, price, fee, at, pid],
            )
    resp = client.get(
        "/api/tax/exports/gains",
        params={"portfolio_id": pid, "year": 2025},
        headers=alice["headers"],
    )
    assert resp.status_code == 200, resp.text
    (row,) = _rows(resp.text)
    assert (row["proceeds"], row["cost_basis"], row["gain"]) == ("299.35", "200.65", "98.70")


def test_acting_as_a_viewer_from_the_shell_cannot_write_either(client, people, book):
    """``stonks tax settings --user`` acts as that person with a bare Scope:
    a viewer is refused like the API refuses them (403 above)."""
    from stonks.app.tax import LotPicksUpdate, TaxService, TaxSettingsUpdate
    from stonks.auth.errors import PermissionDenied

    service = TaxService(client.app.state.services.context)
    viewer = Scope(user_id=people["vic"]["id"], role=Role.VIEWER)
    with pytest.raises(PermissionDenied):
        service.update_settings(viewer, book["pid"], TaxSettingsUpdate(jurisdiction="eu"))
    with pytest.raises(PermissionDenied):
        service.set_picks(
            viewer, book["pid"], LotPicksUpdate(sell_fill_id=book["fills"]["o3"], picks=[])
        )
    assert service.settings(book["pid"]).jurisdiction == "us"


def test_cyprus_jurisdiction_exempts_gains_and_names_the_rule(client, people, book, settings):
    """REQ-BOOKS-TAX-16: under cy gains show as exempt and stay out of the
    estimate, with the rule and the adviser note on the view."""
    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    put = client.put("/api/tax/settings", params=q, json={"jurisdiction": "cy"}, headers=alice)
    assert put.status_code == 200, put.text
    view = put.json()
    assert view["jurisdiction"] == "cy" and view["domicile"] == "non_domiciled"
    assert "listed securities" in view["exemption"]
    assert "adviser" in view["adviser_note"]
    year = client.get("/api/tax/year", params={**q, "year": 2025}, headers=alice).json()
    assert year["exempt"] is True and year["estimated_tax"] == 0.0
    assert year["exemption"] == view["exemption"]
    preview = client.get(
        "/api/tax/preview",
        params={**q, "ticker": "UP.US", "side": "sell", "quantity": 8, "price": 130.0},
        headers=alice,
    ).json()
    assert preview["realized_gain"] > 0 and preview["estimated_tax"] == 0.0
    assert preview["exempt"] is True


def test_dividend_year_shows_sdc_for_a_domiciled_owner_only(client, people, book, settings):
    """REQ-BOOKS-TAX-17, -26: SDC at the dividend year's rate when
    domiciled, none when non-domiciled; the change is audited and the
    view follows it at once."""
    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    client.put("/api/tax/settings", params=q, json={"jurisdiction": "cy"}, headers=alice)
    non_dom = client.get("/api/tax/dividends", params={**q, "year": 2025}, headers=alice)
    assert non_dom.status_code == 200, non_dom.text
    got = non_dom.json()
    assert got["domicile"] == "non_domiciled"
    assert got["gross"] == 20.0 and got["withholding"] == 3.0
    assert got["contribution"] == 0.0 and got["contribution_rate"] == 0.0
    put = client.put("/api/tax/settings", params=q, json={"domicile": "domiciled"}, headers=alice)
    assert put.status_code == 200 and put.json()["domicile"] == "domiciled"
    dom = client.get("/api/tax/dividends", params={**q, "year": 2025}, headers=alice).json()
    assert dom["contribution_rate"] == 0.17
    assert dom["contribution"] == 20.0 * 0.17
    assert dom["dividends"][0]["contribution"] == 20.0 * 0.17
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT details_json FROM audit_log WHERE action = 'tax_settings.update'"
            " AND target_id = ? ORDER BY id",
            [book["pid"]],
        )
    # The old and the new value, of the changed field only (REQ-BOOKS-X-8).
    details = json.loads(rows[-1]["details_json"])
    assert details["new"] == {"domicile": "domiciled"}
    assert set(details["old"]) == {"domicile"} and details["old"] != details["new"]
    bob = client.get(
        "/api/tax/dividends", params={**q, "year": 2025}, headers=people["bob"]["headers"]
    )
    assert bob.status_code == 404


TAX_FILES = (
    ("/api/tax/exports/gains", {"year": 2025}),
    ("/api/tax/exports/dividends", {"year": 2025}),
    ("/api/tax/exports/lots", {"as_of": "2025-09-30"}),
)


def test_tax_files_say_estimate_name_rules_and_count_missing(client, people, book):
    """REQ-BOOKS-TAX-12, -23, REQ-QUAL-COMP-8, REQ-QUAL-I18N-7: every tax
    file opens with notes, and the open lots with no price are counted."""
    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    for path, extra in TAX_FILES:
        text = client.get(path, params=q | extra, headers=alice).text
        notes = _notes(text)
        assert "not a tax filing and not tax advice" in notes[0], path
        assert any("Rules: United States (us)" in n and "oldest first" in n for n in notes)
        assert any("Any other jurisdiction is not supported" in n for n in notes)
        assert any("a missing amount" in n for n in notes)
    lots = client.get("/api/tax/exports/lots", params=q | {"as_of": "2025-09-30"}, headers=alice)
    rows = _rows(lots.text)
    assert all(r["gap"] == "no price on or before 2025-09-30" for r in rows)
    assert any(f"{len(rows)} rows have a missing amount" in n for n in _notes(lots.text))


def test_tax_files_and_views_are_no_store_and_owner_only(client, people, book):
    """REQ-BOOKS-SEC-3: no cache keeps a tax file, and another person's
    portfolio is a 404."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    q = {"portfolio_id": book["pid"]}
    for path, extra in TAX_FILES:
        mine = client.get(path, params=q | extra, headers=alice)
        assert mine.status_code == 200, path
        assert "no-store" in mine.headers["cache-control"], path
        assert client.get(path, params=q | extra, headers=bob).status_code == 404, path


def test_tax_views_carry_the_estimate_notice(client, people, book):
    """REQ-BOOKS-TAX-12: the API and MCP tax results say estimate, not advice."""
    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    year = client.get("/api/tax/year", params=q | {"year": 2025}, headers=alice).json()
    dividends = client.get("/api/tax/dividends", params=q | {"year": 2025}, headers=alice)
    settings = client.get("/api/tax/settings", params=q, headers=alice).json()
    for view in (year, dividends.json(), settings):
        assert "not tax advice" in view["notice"]
    assert "State and local tax are not included" in settings["coverage"]
    assert "not supported" in settings["supported"]


# ---- UK share matching and the yearly tax pack (REQ-BOOKS-TAX-21, -22) --------------


def test_the_uk_jurisdiction_matches_shares_and_names_the_rule(client, people, book):
    """The 2 shares bought back within 30 days supply 2 of the 12 sold, the
    rest takes the pool's average cost. The lot method has no say."""
    alice = people["alice"]["headers"]
    q = {"portfolio_id": book["pid"]}
    body = {"jurisdiction": "uk", "lot_method": "specific"}
    put = client.put("/api/tax/settings", params=q, json=body, headers=alice)
    assert put.status_code == 200, put.text
    assert "section 104" in put.json()["matching_rule"]
    got = client.get("/api/tax/exports/gains", params=q | {"year": 2025}, headers=alice)
    rows = _rows(got.text)
    assert [(r["matching"], r["quantity"], r["cost_basis"], r["gain"]) for r in rows] == [
        ("thirty_days", "2", "190.00", "-10.00"),
        ("section_104", "10", "1100.00", "-200.00"),
    ]
    lots = client.get("/api/tax/exports/lots", params=q | {"as_of": "2025-09-30"}, headers=alice)
    (pool,) = _rows(lots.text)
    assert (pool["matching"], pool["quantity"], pool["cost_basis"]) == (
        "section_104",
        "10",
        "1100.00",
    )
    sell = {"ticker": "UP.US", "side": "sell", "quantity": 5, "price": 120.0}
    preview = client.get("/api/tax/preview", params=q | sell, headers=alice).json()
    (lot,) = preview["lots"]
    assert (lot["matching"], lot["cost_basis"], lot["gain"]) == ("section_104", 550.0, 50.0)


def _pack(client, pid: str, year: int, headers) -> dict[str, str]:
    got = client.get(
        "/api/tax/exports/pack", params={"portfolio_id": pid, "year": year}, headers=headers
    )
    assert got.status_code == 200, got.text
    assert got.headers["content-type"] == "application/zip"
    assert f"tax-pack-{pid}-{year}.zip" in got.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(got.content)) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist()}


def test_the_tax_pack_holds_every_yearly_file(client, people, book, settings):
    alice = people["alice"]
    pid = book["pid"]
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE fills SET fee = 1.5 WHERE id = ?", [book["fills"]["o1"]])
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('c1', ?, 'fake', 'active', 't', 't')",
            [alice["id"]],
        )
        for pid_, kind, amount, ccy, day, text in [
            ("a1", "fee", -4.0, "USD", "2025-05-01", "=data fee"),
            ("a2", "interest", 2.5, "CHF", "2025-06-01", "cash interest"),
            ("a3", "interest", 9.0, "USD", "2024-06-01", "another year"),
        ]:
            state.execute(
                "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
                " provider_activity_id, kind, amount, currency, trade_date, description, synced_at)"
                " VALUES ('c1', ?, 'x', ?, ?, ?, ?, ?, ?, 't')",
                [pid, pid_, kind, amount, ccy, day, text],
            )
        for kind, ticker, amount in [("borrow_fee", "UP.US", -3.0), ("debit_interest", None, -1.0)]:
            state.execute(
                "INSERT INTO financing_charges (portfolio_id, as_of, ticker, kind, amount, days,"
                " recorded_at) VALUES (?, '2025-07-01', ?, ?, ?, 1, 't')",
                [pid, ticker, kind, amount],
            )
    files = _pack(client, pid, 2025, alice["headers"])
    assert sorted(files) == [
        "README.txt",
        "dividends-2025.csv",
        "fees-2025.csv",
        "gains-2025.csv",
        "interest-2025.csv",
        "open-lots-2025-12-31.csv",
    ]
    fees = _rows(files["fees-2025.csv"])
    assert [(r["day"], r["source"], r["amount_base"], r["in_gains"]) for r in fees] == [
        ("2025-01-02", "trade", "1.50", "yes"),
        ("2025-05-01", "broker", "4.00", "no"),
        ("2025-07-01", "financing", "3.00", "no"),
    ]
    assert fees[1]["description"] == "'=data fee"  # no spreadsheet formula
    interest = _rows(files["interest-2025.csv"])
    assert [(r["source"], r["amount"], r["amount_base"]) for r in interest] == [
        ("broker", "2.50", ""),  # no CHF rate is stored: left empty, never guessed
        ("financing", "-1.00", "-1.00"),
    ]
    readme = files["README.txt"]
    assert "not tax advice" in readme and "Base currency: USD" in readme
    assert "interest-2025.csv" in readme and "1 with no USD amount" in readme
    # every file of the pack says what it is, and marks and counts missing amounts
    for name, text in files.items():
        if name.endswith(".csv"):
            assert "not a tax filing and not tax advice" in _notes(text)[0], name
    assert interest[0]["gap"] == "no FX rate from CHF to USD on 2025-06-01"
    assert any("1 row has a missing amount" in n for n in _notes(files["interest-2025.csv"]))
    # the same bytes as the single files
    gains = client.get(
        "/api/tax/exports/gains",
        params={"portfolio_id": pid, "year": 2025},
        headers=alice["headers"],
    )
    assert files["gains-2025.csv"] == gains.text


def test_the_tax_pack_of_the_running_year_and_its_refusals(client, people, book):
    from datetime import UTC, datetime

    today = datetime.now(UTC).date()
    alice = people["alice"]["headers"]
    files = _pack(client, book["pid"], today.year, alice)
    assert f"open-lots-{today.isoformat()}.csv" in files
    if (today.month, today.day) != (12, 31):
        assert "still runs" in files["README.txt"]
    q = {"portfolio_id": book["pid"], "year": today.year + 1}
    assert client.get("/api/tax/exports/pack", params=q, headers=alice).status_code == 422
    q["year"] = 2025
    bob = people["bob"]["headers"]
    assert client.get("/api/tax/exports/pack", params=q, headers=bob).status_code == 404
