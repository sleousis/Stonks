"""The data pages' API: the list of bars set aside (REQ-DATA-QUAL-11), paged
lists (REQ-DATA-PERF-2), no raw vendor text for anyone but admins
(REQ-DATA-SURF-14), and what our data holds back (REQ-DATA-FRESH-8)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from stonks.accounts import PortfolioRepository, Role
from stonks.accounts.scope import Scope
from stonks.production.halts import trip_halt
from stonks.production.live.stages import change_stage
from stonks.production.price_check import PriceCheckItem, PriceCheckReport, record_check
from stonks.production.price_loss import VENDOR_ACTOR
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

#: Text only a vendor or a library would write.
RAW = "VENDOR-RAW-7f3 500 Server Error"


# ---- the list of bars set aside (REQ-DATA-QUAL-11) ---------------------------------


def _set_aside(settings, rows: list[tuple[str, datetime, str]]) -> None:
    with DuckDBLake(settings.lake.path) as lake:
        for ticker, at, reasons in rows:
            lake.con.execute(
                "INSERT INTO quarantined_bars (ticker, timestamp, interval, open, high, low,"
                " close, adj_close, volume, reasons, source, quarantined_at)"
                " VALUES (?, ?, '1d', 5, 5, 5, 5, 5, 10, ?, 'fake', ?)",
                [ticker, at, reasons, datetime(2026, 3, 1)],
            )


@pytest.fixture
def set_aside(settings, seeded):
    _set_aside(
        settings,
        [
            ("QA.US", datetime(2026, 1, 5), "price_spike"),
            ("QA.US", datetime(2026, 1, 9, 16), "missing_price,high_below_low"),
            ("QB.US", datetime(2026, 2, 2), "price_spike,duplicate_timestamp"),
        ],
    )


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("", 3),
        ("ticker=QA.US", 2),
        ("reason=price_spike", 2),
        ("reason=high_below_low", 1),
        ("start=2026-01-09", 2),
        ("end=2026-01-09", 2),  # the whole last day counts
        ("start=2026-01-09&end=2026-01-09", 1),
        ("ticker=QA.US&reason=price_spike&end=2026-01-31", 1),
        ("ticker=QB.US&reason=missing_price", 0),
    ],
)
def test_bars_set_aside_filter_by_ticker_day_and_reason(client, people, set_aside, query, found):
    page = client.get(f"/api/data/quarantine?{query}", headers=people["ada"]["headers"]).json()
    assert page["total"] == found == len(page["items"])


def test_a_wrong_reason_or_range_is_refused(client, people, set_aside):
    ada = people["ada"]["headers"]
    assert client.get("/api/data/quarantine?reason=nope", headers=ada).status_code == 422
    backwards = client.get("/api/data/quarantine?start=2026-02-01&end=2026-01-01", headers=ada)
    assert backwards.status_code == 422
    assert "first day" in backwards.json()["detail"]


# ---- paged lists (REQ-DATA-PERF-2) -------------------------------------------------

PAGED = (
    "/api/market/coverage",
    "/api/market/instruments",
    "/api/ingest/runs",
    "/api/data/quarantine",
    "/api/statements/flags",
    "/api/universes",
    "/api/universes/exchanges",
)


@pytest.fixture
def crowded(settings, seeded):
    """620 instruments, each with bars, a run and a bar set aside."""
    with DuckDBLake(settings.lake.path) as lake:
        con = lake.con
        con.execute(
            "INSERT INTO instruments (id, name, asset_class)"
            " SELECT 'P' || lpad(i::VARCHAR, 4, '0') || '.US', 'Name ' || i, 'equity'"
            " FROM range(620) t(i)"
        )
        con.execute(
            "INSERT INTO bars (ticker, timestamp, interval, open, high, low, close, adj_close,"
            " volume) SELECT 'P' || lpad(i::VARCHAR, 4, '0') || '.US', TIMESTAMP '2026-03-02',"
            " '1d', 5, 5, 5, 5, 5, 10 FROM range(620) t(i)"
        )
        con.execute(
            "INSERT INTO ingest_runs (id, source, kind, started_at, status)"
            " SELECT 10000 + i, 'fake', 'prices', TIMESTAMP '2026-03-02', 'ok' FROM range(620) t(i)"
        )
    _set_aside(
        settings, [(f"P{i:04d}.US", datetime(2026, 1, 5), "price_spike") for i in range(620)]
    )


@pytest.mark.parametrize("path", PAGED)
def test_every_data_list_is_paged_50_by_default_and_500_at_most(client, people, path):
    vic = people["vic"]["headers"]
    page = client.get(path, headers=vic).json()
    assert page["limit"] == 50
    assert client.get(path, params={"limit": 500}, headers=vic).json()["limit"] == 500
    # more is served as the maximum, not refused (REQ-BOOKS-LIM-3)
    assert client.get(path, params={"limit": 501}, headers=vic).json()["limit"] == 500


@pytest.mark.parametrize("path", PAGED[:4])
def test_a_long_list_never_comes_back_whole(client, people, crowded, path):
    vic = people["vic"]["headers"]
    first = client.get(path, headers=vic).json()
    assert len(first["items"]) == 50 and first["total"] >= 620
    largest = client.get(path, params={"limit": 500}, headers=vic).json()
    assert len(largest["items"]) == 500


# ---- no raw vendor text, paths or keys (REQ-DATA-SURF-14) --------------------------


@pytest.fixture
def poisoned(settings, seeded, monkeypatch):
    """Every place that keeps an error now holds raw vendor text and a path."""
    raw = f"{RAW}: cannot open {settings.lake.path}"

    def boom(*args, **kwargs):
        raise OSError(raw)

    monkeypatch.setattr("stonks.production.health._freshness", boom)
    monkeypatch.setattr("stonks.app.ingest.build_source", boom)
    monkeypatch.setattr("stonks.app.market.MarketDataService.compute_breadth", boom)
    with DuckDBLake(settings.lake.path) as lake:
        old = lake.open_ingest_run("eodhd", "prices")  # stored before error_detail existed
        lake.close_ingest_run(old, 0, 1, "error", error=raw)
        new = lake.open_ingest_run("eodhd", "prices")
        lake.close_ingest_run(new, 1, 1, "partial", error="Some failed.", error_detail=raw)
    with SqliteState(settings.state.path) as state:
        items = (
            PriceCheckItem("UP.US", "unknown", f"yahoo failed: {raw}", "yahoo"),  # an old row
            PriceCheckItem(
                "FLAT.US", "unknown", "yahoo could not be read", "yahoo", error_detail=raw
            ),
        )
        report = PriceCheckReport(date(2026, 4, 1), "yahoo", "unavailable", items, "")
        record_check(state, report, checked_at=datetime(2026, 4, 1, tzinfo=UTC), halt_id=None)


def _leaks(settings, text: str) -> list[str]:
    folder = settings.lake.path.parent
    secrets = [RAW.split()[0], settings.lake.path.name]
    for path in (folder, settings.state.path.parent):
        secrets += [str(path), json.dumps(str(path))[1:-1], path.as_posix()]
    return [s for s in dict.fromkeys(secrets) if s in text]


@pytest.mark.parametrize("who", ["vic", "alice"])
def test_no_read_shows_a_viewer_or_trader_raw_errors_or_paths(
    client, app, settings, people, poisoned, who
):
    headers = people[who]["headers"]
    read = 0
    for path, item in app.openapi()["paths"].items():
        op = item.get("get")
        if op is None or "{" in path or not path.startswith("/api/"):
            continue
        if any(p.get("required") for p in op.get("parameters", [])) or "stream" in path:
            continue
        res = client.get(path, headers=headers)
        if res.status_code == 200:
            read += 1
        assert not _leaks(settings, res.text), path
    assert read > 40  # the sweep really read the API


def test_an_admin_reads_the_raw_error_apart_from_the_plain_one(client, people, poisoned):
    ada, vic = people["ada"]["headers"], people["vic"]["headers"]

    def rows(path: str, headers) -> list[dict]:
        body = client.get(path, headers=headers).json()
        return body if isinstance(body, list) else body.get("items") or body["checks"]

    for path, pick in (
        ("/api/ingest/runs", lambda r: r["status"] in ("error", "partial")),
        ("/api/health/price-check", lambda r: r["status"] == "unknown"),
        ("/api/sources", lambda r: not r["configured"]),
        ("/api/health/report", lambda r: r["name"] == "freshness"),
    ):
        mine = [r for r in rows(path, ada) if pick(r)]
        theirs = [r for r in rows(path, vic) if pick(r)]
        assert mine and len(mine) == len(theirs), path
        assert all(RAW in r["error_detail"] for r in mine), path
        assert all(r["error_detail"] is None for r in theirs), path
        # the plain words are the same for everyone
        plain = [r.get("error") or r.get("detail") for r in mine]
        assert plain == [r.get("error") or r.get("detail") for r in theirs], path
        assert all(plain) and not any(RAW in p for p in plain), path


# ---- what our data holds back (REQ-DATA-FRESH-8) -----------------------------------


def _snapshot(state: SqliteState, pid: str, positions: dict[str, float]) -> None:
    state.execute(
        "INSERT INTO portfolio_snapshots (portfolio_id, as_of, taken_at, cash, positions_json,"
        " total_value) VALUES (?, '2026-04-02', '2026-04-02T21:00:00+00:00', 0, ?, 100)",
        [pid, json.dumps(positions)],
    )


@pytest.fixture
def books(settings, people):
    """Alice has a paper and a live book, Bob a paper one."""
    with SqliteState(settings.state.path) as state:
        repo = PortfolioRepository(state)
        out = {}
        for key, owner in (("paper", "alice"), ("live", "alice"), ("bob", "bob")):
            out[key] = repo.create(Scope(people[owner]["id"], Role.TRADER), name=key).id
        for to in ("gateway_readonly", "broker_paper", "live_small"):
            change_stage(
                state, out["live"], to, actor="user:test", reason="test",  # type: ignore[arg-type]
                gate_report={"target": to, "passed": True},
            )  # fmt: skip
        _snapshot(state, out["paper"], {"OLD.US": 1.0})
        _snapshot(state, out["live"], {"GAP.US": 2.0, "OLD.US": 1.0})
        _snapshot(state, out["bob"], {"BOB.US": 3.0})
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status, summary_json) VALUES (?, ?, 'ok', ?)",
            [
                "tick_2026-04-02_holds",
                "2099-04-02T21:00:00+00:00",
                json.dumps(
                    {
                        "portfolios": {
                            out["paper"]: {"stale_buys_dropped": ["OLD.US", "ASIDE.US"]},
                            out["live"]: {
                                "stale_buys_dropped": ["GONE.US", "OLD.US"],
                                "not_trading_dropped": ["GONE.US"],
                            },
                            out["bob"]: {"stale_buys_dropped": ["BOB.US"]},
                        }
                    }
                ),
            ],
        )
        report = PriceCheckReport(
            date(2026, 4, 2), "yahoo", "gaps", (PriceCheckItem("GAP.US", "gap", "off by 4%"),), ""
        )
        record_check(state, report, checked_at=datetime(2026, 4, 2, tzinfo=UTC), halt_id=None)
    _set_aside(settings, [("ASIDE.US", datetime(2026, 4, 1), "price_spike")])
    return out


def _held(view: dict) -> dict[str, tuple[str, list[tuple[str, bool]]]]:
    return {
        o["ticker"]: (o["reason"], [(b["portfolio_name"], b["live"]) for b in o["books"]])
        for o in view["held_orders"]
    }


def test_a_lost_price_source_names_only_the_real_money_books_it_stops(
    client, people, books, settings
):
    """REQ-DATA-LOSS-2: a halt on one portfolio never reads as one on all."""
    with SqliteState(settings.state.path) as state:
        for name in ("live", "bob"):
            trip_halt(
                state, "operational", reason="EODHD gave no prices", actor=VENDOR_ACTOR,
                portfolio_id=books[name],
            )  # fmt: skip
        state.execute(
            "UPDATE tick_runs SET summary_json = json_set(summary_json,"
            " '$.portfolios.' || json_quote(?) || '.fallback_buys_dropped', json('[\"OLD.US\"]'))"
            " WHERE summary_json LIKE '%OLD.US%'",
            [books["live"]],
        )
    view = client.get("/api/data/holds", headers=people["alice"]["headers"]).json()
    assert view["halt"]["reason"] == "source_gone"
    assert [(b["portfolio_name"], b["live"]) for b in view["halt"]["books"]] == [("live", True)]
    assert _held(view)["OLD.US"][0] == "backup_source"


def test_held_orders_name_the_ticker_the_reason_and_paper_or_live(client, people, books):
    view = client.get("/api/data/holds", headers=people["alice"]["headers"]).json()
    assert view["halt"] is None
    assert _held(view) == {
        "ASIDE.US": ("quarantine", [("paper", False)]),
        "GAP.US": ("price_gap", [("live", True)]),
        "GONE.US": ("not_trading", [("live", True)]),
        "OLD.US": ("stale_price", [("live", True), ("paper", False)]),
    }
    assert all(o["detail"] and o["as_of"] == "2026-04-02" for o in view["held_orders"])
    held = {t["ticker"]: t["live"] for t in view["held_tickers"]}
    assert held == {"GAP.US": True, "OLD.US": True}


def test_nobody_sees_another_persons_books(client, people, books):
    bob = client.get("/api/data/holds", headers=people["bob"]["headers"]).json()
    assert _held(bob) == {"BOB.US": ("stale_price", [("bob", False)])}
    for who in ("vic", "ada"):
        res = client.get("/api/data/holds", headers=people[who]["headers"])
        assert books["bob"] not in res.text and books["live"] not in res.text


def _halt(settings, reason: str) -> None:
    with SqliteState(settings.state.path) as state:
        trip_halt(
            state, "operational", reason=reason, actor="service:health", scope="global",
            on=datetime.now(UTC).date(),
        )  # fmt: skip


def test_a_stale_data_halt_names_its_tickers_and_every_book_it_covers(
    client, people, books, settings
):
    _halt(settings, "health: freshness:OLD.US, freshness:ZZ.US, stuck_ticks and 4 more")
    halt = client.get("/api/data/holds", headers=people["alice"]["headers"]).json()["halt"]
    assert halt["reason"] == "stale_price"
    assert halt["tickers"] == ["OLD.US", "ZZ.US"] and halt["more"] == 4
    assert [(b["portfolio_name"], b["live"]) for b in halt["books"]] == [
        ("live", True),
        ("paper", False),
    ]


def test_a_price_check_halt_names_the_tickers_that_disagree(client, people, books, settings):
    _halt(settings, "price check: most prices disagree")
    halt = client.get("/api/data/holds", headers=people["alice"]["headers"]).json()["halt"]
    assert (halt["reason"], halt["tickers"]) == ("price_gap", ["GAP.US"])


def test_a_halt_for_a_stuck_run_is_not_a_data_hold(client, people, books, settings):
    _halt(settings, "health: stuck_ticks")
    assert client.get("/api/data/holds", headers=people["alice"]["headers"]).json()["halt"] is None


def test_an_empty_install_holds_nothing(client, people):
    view = client.get("/api/data/holds", headers=people["vic"]["headers"]).json()
    assert view == {"halt": None, "held_orders": [], "held_tickers": []}


def test_only_an_admin_sees_what_a_sources_licence_allows(client, people, settings):
    """REQ-DATA-SRC-11: recorded per source in settings, shown to admins."""
    settings.sources.yahoo.licence = "commercial"
    rows = client.get("/api/sources", headers=people["ada"]["headers"]).json()
    assert {r["id"]: r["licence"] for r in rows} == {
        "eodhd": "personal",
        "yahoo": "commercial",
        "defillama": "personal",
    }
    rows = client.get("/api/sources", headers=people["alice"]["headers"]).json()
    assert {r["licence"] for r in rows} == {None}


def test_every_source_in_settings_records_its_licence():
    from stonks.config import SourcesConfig

    sources = SourcesConfig()
    for name in type(sources).model_fields:
        if name != "guard":  # size limits, not a source
            assert getattr(sources, name).licence in ("personal", "commercial"), name
