"""Trader-ready UX routes (roadmap 13.2, 13.4, 13.5, 13.6, 13.8, 13.12):
the first-run guide, watchlists, charts, the leaderboard and tear sheets,
your own risk limits and CSV exports. Every route is scoped to the caller."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime

import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

LEGACY = {"Authorization": "Bearer test-token-123"}  # the bootstrap admin, owns pf_default


def _rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


# ---- watchlists (13.4) -----------------------------------------------------------


def test_watchlists_are_yours_alone(client, people):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    made = client.post(
        "/api/watchlists",
        json={"name": " Tech ", "tickers": ["aapl.us", " MSFT.US", "AAPL.US", ""]},
        headers=alice,
    )
    assert made.status_code == 201, made.text
    wl = made.json()
    assert wl["name"] == "Tech" and wl["tickers"] == ["AAPL.US", "MSFT.US"]
    wid = wl["id"]

    assert client.get("/api/watchlists", headers=alice).json()["total"] == 1
    assert client.get("/api/watchlists", headers=bob).json()["total"] == 0
    assert client.get(f"/api/watchlists/{wid}", headers=bob).status_code == 404
    assert (
        client.patch(f"/api/watchlists/{wid}", json={"name": "x"}, headers=bob).status_code == 404
    )
    assert client.delete(f"/api/watchlists/{wid}", headers=bob).status_code == 404
    assert client.get(f"/api/watchlists/{wid}", headers=people["ada"]["headers"]).status_code == 404

    edited = client.patch(
        f"/api/watchlists/{wid}", json={"tickers": ["UP.US", "DOWN.US"]}, headers=alice
    )
    assert edited.status_code == 200 and edited.json()["tickers"] == ["UP.US", "DOWN.US"]
    assert edited.json()["name"] == "Tech"

    clash = client.post("/api/watchlists", json={"name": "Tech"}, headers=alice)
    assert clash.status_code == 409
    other = client.post("/api/watchlists", json={"name": "Tech"}, headers=bob)
    assert other.status_code == 201  # names are unique per person only

    assert client.delete(f"/api/watchlists/{wid}", headers=alice).status_code == 204
    assert client.get(f"/api/watchlists/{wid}", headers=alice).status_code == 404


def test_watchlist_validation_and_viewers(client, people):
    alice = people["alice"]["headers"]
    bad = client.post("/api/watchlists", json={"name": "x", "tickers": ["=cmd()"]}, headers=alice)
    assert bad.status_code == 422
    blank = client.post("/api/watchlists", json={"name": "   "}, headers=alice)
    assert blank.status_code == 422
    vic = people["vic"]["headers"]
    assert client.post("/api/watchlists", json={"name": "v"}, headers=vic).status_code == 403
    assert client.get("/api/watchlists", headers=vic).status_code == 200


# ---- onboarding (13.2) -----------------------------------------------------------


@pytest.fixture
def telegram_ready(monkeypatch):
    """This server can send on Telegram, so the alerts step can be finished."""
    monkeypatch.setenv("STONKS_TELEGRAM_BOT_TOKEN", "1:for-tests")


@pytest.fixture
def nothing_ready(monkeypatch):
    for name in ("STONKS_VAPID_PUBLIC_KEY", "STONKS_TELEGRAM_BOT_TOKEN"):
        monkeypatch.delenv(name, raising=False)


def test_the_alerts_step_waits_for_a_server_that_can_send(client, people, nothing_ready):
    """REQ-NOTIF-PREF-16: with no push and no Telegram nobody can turn alerts
    on, so the guide says so and is complete without that step."""
    vic = people["vic"]["headers"]
    view = client.get("/api/onboarding", headers=vic).json()
    assert view["alert_channels"] == []
    assert next(s for s in view["steps"] if s["id"] == "alerts")["optional"] is True
    for step in ("account", "follow"):
        last = client.put(f"/api/onboarding/steps/{step}", json={"state": "done"}, headers=vic)
    assert last.json()["complete"] is True


def test_the_guide_names_the_channels_this_server_can_send_on(client, people, telegram_ready):
    view = client.get("/api/onboarding", headers=people["vic"]["headers"]).json()
    assert "telegram" in view["alert_channels"]
    assert next(s for s in view["steps"] if s["id"] == "alerts")["optional"] is False


def test_onboarding_steps_are_stored_per_person(client, people, telegram_ready):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    first = client.get("/api/onboarding", headers=alice).json()
    assert [s["id"] for s in first["steps"]] == ["account", "portfolio", "data", "follow", "alerts"]
    assert first["show"] is True and first["complete"] is False
    assert all(s["state"] == "todo" for s in first["steps"])
    # The server says which steps may wait, so every client shows the same guide.
    assert {s["id"] for s in first["steps"] if s["optional"]} == {"portfolio", "data"}

    skipped = client.put("/api/onboarding/steps/alerts", json={"state": "skipped"}, headers=alice)
    assert skipped.status_code == 200, skipped.text
    assert {s["id"]: s["state"] for s in skipped.json()["steps"]}["alerts"] == "skipped"
    # Bob's guide is his own.
    bob_view = client.get("/api/onboarding", headers=bob).json()
    assert {s["id"]: s["state"] for s in bob_view["steps"]}["alerts"] == "todo"

    # A watchlist shows the data step done, whatever was stored.
    client.post("/api/watchlists", json={"name": "Mine", "tickers": ["UP.US"]}, headers=alice)
    view = client.put("/api/onboarding/steps/data", json={"state": "todo"}, headers=alice).json()
    data = next(s for s in view["steps"] if s["id"] == "data")
    assert data == {"id": "data", "state": "done", "derived": True, "optional": True}

    back = client.put("/api/onboarding/steps/alerts", json={"state": "todo"}, headers=alice)
    assert {s["id"]: s["state"] for s in back.json()["steps"]}["alerts"] == "todo"

    closed = client.put("/api/onboarding", json={"dismissed": True}, headers=alice).json()
    assert closed["dismissed"] is True and closed["show"] is False
    reopened = client.put("/api/onboarding", json={"dismissed": False}, headers=alice).json()
    assert reopened["show"] is True

    unknown = client.put("/api/onboarding/steps/nope", json={"state": "done"}, headers=alice)
    assert unknown.status_code == 422


def test_onboarding_counts_a_linked_telegram_chat_as_alerts_on(
    client, people, settings, telegram_ready
):
    """Alerts can reach you on Telegram alone, with no push device
    (docs/without-a-broker.md)."""
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO telegram_links (chat_id, user_id, username, linked_at)"
            " VALUES ('4242', ?, 'alice_tg', ?)",
            [alice["id"], datetime.now(UTC).isoformat()],
        )
    view = client.get("/api/onboarding", headers=alice["headers"]).json()
    alerts = next(s for s in view["steps"] if s["id"] == "alerts")
    assert alerts == {"id": "alerts", "state": "done", "derived": True, "optional": False}


def test_onboarding_completes_when_every_step_is_done_or_skipped(client, people):
    vic = people["vic"]["headers"]  # viewers can use the guide too
    for step in ("account", "portfolio", "data", "follow"):
        assert (
            client.put(f"/api/onboarding/steps/{step}", json={"state": "done"}, headers=vic)
        ).status_code == 200
    last = client.put("/api/onboarding/steps/alerts", json={"state": "skipped"}, headers=vic)
    assert last.json()["complete"] is True and last.json()["show"] is False


def test_onboarding_completes_without_the_optional_steps(client, people):
    """FR-01: a paper portfolio and a watchlist are optional, as the console says."""
    vic = people["vic"]["headers"]
    for step in ("account", "follow"):
        client.put(f"/api/onboarding/steps/{step}", json={"state": "done"}, headers=vic)
    last = client.put("/api/onboarding/steps/alerts", json={"state": "skipped"}, headers=vic)
    view = last.json()
    states = {s["id"]: s["state"] for s in view["steps"]}
    assert states["portfolio"] == "todo"
    assert view["complete"] is True and view["show"] is False


def test_id14_the_guide_leaves_out_steps_the_role_cannot_do(client, people):
    """REQ-ACCT-ID-14: a viewer may follow and open a paper portfolio, but
    cannot save a watchlist, so that step is left out, not shown as failed."""

    def ids(name: str) -> list[str]:
        view = client.get("/api/onboarding", headers=people[name]["headers"]).json()
        return [s["id"] for s in view["steps"]]

    assert ids("vic") == ["account", "portfolio", "follow", "alerts"]
    assert ids("alice") == ids("ada") == ["account", "portfolio", "data", "follow", "alerts"]


def test_the_system_checklist_is_for_admins(client, people):
    assert (
        client.get("/api/onboarding/system", headers=people["alice"]["headers"]).status_code == 403
    )
    got = client.get("/api/onboarding/system", headers=people["ada"]["headers"])
    assert got.status_code == 200, got.text
    checks = {c["id"]: c for c in got.json()["checks"]}
    assert set(checks) == {"data_source", "first_ingest", "strategies", "backup", "scheduler"}
    assert checks["strategies"]["done"] is True  # the seeded strategies
    assert checks["backup"]["done"] is False
    assert checks["scheduler"]["done"] is False and checks["scheduler"]["detail"]
    assert got.json()["complete"] is False


def test_the_data_source_check_passes_on_yahoo_with_no_key(client, people, monkeypatch):
    """No EODHD key: the daily price update reads Yahoo, which needs none,
    so the install has a working data source (docs/without-a-broker.md)."""
    monkeypatch.delenv("EODHD_API_KEY", raising=False)
    got = client.get("/api/onboarding/system", headers=people["ada"]["headers"]).json()
    check = next(c for c in got["checks"] if c["id"] == "data_source")
    assert check["done"] is True, check
    assert "yahoo" in check["detail"]


# ---- charts (13.5) ---------------------------------------------------------------


def _signal(settings, ticker: str, kind: str = "entry") -> None:
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT OR REPLACE INTO signal_events (as_of, strategy_id, ticker, kind, tick_id, strength,"
            " reason_json, created_at) VALUES ('2026-03-20', 'bah_active', ?, ?, 't', 0.5, ?, ?)",
            [ticker, kind, json.dumps({"text": "trend is up"}), datetime.now(UTC).isoformat()],
        )


def test_a_chart_has_bars_your_fills_and_signals(client, settings, people):
    _signal(settings, "UP.US")
    own = client.get("/api/charts/UP.US", headers=LEGACY)
    assert own.status_code == 200, own.text
    body = own.json()
    assert body["ticker"] == "UP.US" and body["interval"] == "1d" and len(body["bars"]) > 100
    assert body["portfolio_id"] == "pf_default"
    assert body["fills"] and body["fills"][0]["side"] == "buy"
    assert body["signals"] == [
        {
            "as_of": "2026-03-20",
            "strategy_id": "bah_active",
            "kind": "entry",
            "strength": 0.5,
            "reason": "trend is up",
            "target_weight": None,
            "strategy_name": None,
        }
    ]
    # The model book's weight after that day's run, when the strategy has one.
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT OR REPLACE INTO signals (as_of, strategy_id, ticker, tick_id, score, rank,"
            " model_weight) VALUES ('2026-03-20', 'bah_active', 'UP.US', 't', 0.5, 1, 0.25)"
        )
    weighted = client.get("/api/charts/UP.US", headers=LEGACY).json()
    assert weighted["signals"][0]["target_weight"] == 0.25
    # Fills and signals carry the strategy's plain title next to its id.
    assert "strategy_name" in body["fills"][0]
    limited = client.get("/api/charts/UP.US", params={"limit": 10}, headers=LEGACY).json()
    assert len(limited["bars"]) == 10 and limited["truncated"] is True

    # Alice has no portfolio: bars and signals, no fills. Another book is a 404.
    alice = people["alice"]["headers"]
    hers = client.get("/api/charts/UP.US", headers=alice).json()
    assert hers["fills"] == [] and hers["portfolio_id"] is None and hers["signals"]
    spy = client.get("/api/charts/UP.US", params={"portfolio_id": "pf_default"}, headers=alice)
    assert spy.status_code == 404

    other = client.get(
        "/api/charts/UP.US", params={"strategy_id": "bah_shadow"}, headers=LEGACY
    ).json()
    assert other["signals"] == []
    empty = client.get("/api/charts/NOPE.US", headers=LEGACY).json()
    assert empty["bars"] == [] and empty["fills"] == [] and empty["signals"] == []


def test_compare_rebases_tickers_with_drawdown_and_rolling_sharpe(client, people):
    alice = people["alice"]["headers"]
    resp = client.get(
        "/api/charts/compare",
        params={"tickers": "up.us, DOWN.US,NOPE.US,UP.US", "window": 20},
        headers=alice,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["window"] == 20 and body["missing"] == ["NOPE.US"]
    up, down = body["series"]
    assert (up["ticker"], down["ticker"]) == ("UP.US", "DOWN.US")
    assert up["points"][0]["time"] == down["points"][0]["time"] == body["start"]
    assert up["points"][0]["value"] == down["points"][0]["value"] == 100.0
    assert up["total_return"] > 0 > down["total_return"]
    assert up["max_drawdown"] == 0.0 and down["max_drawdown"] < 0
    assert down["drawdown"][-1]["value"] == pytest.approx(down["total_return"])
    assert up["rolling_sharpe"] and up["sharpe"] > 0 and down["sharpe"] < 0
    assert up["periods_per_year"] == 252
    # every bar is shown: the rolling Sharpe waits for a full window
    assert len(up["rolling_sharpe"]) == len(up["points"]) - 20
    # a shorter range reads the window's bars before it, so it starts on day one
    short = client.get(
        "/api/charts/compare", params={"tickers": "UP.US", "limit": 30}, headers=alice
    ).json()
    series = short["series"][0]
    assert len(series["points"]) == 30
    assert series["rolling_sharpe"][0]["time"] == short["start"]
    assert len(series["rolling_sharpe"]) == 30

    too_many = client.get("/api/charts/compare", params={"tickers": "A,B,C,D,E,F,G"}, headers=alice)
    assert too_many.status_code == 422
    blank = client.get("/api/charts/compare", params={"tickers": " , "}, headers=alice)
    assert blank.status_code == 422
    none = client.get("/api/charts/compare", params={"tickers": "NOPE.US"}, headers=alice).json()
    assert none["series"] == [] and none["start"] is None and none["missing"] == ["NOPE.US"]


def test_compare_from_a_day_counts_dividends_and_splits_from_that_day(client, people, settings):
    """U-23, by hand. PAID.US: 10.00, then a 0.50 dividend, then 9.60. Its
    adjusted first close is 9.50, so 9.60 / 9.50 - 1 = +1.0526%. HALF.US
    splits 2 for 1: 100.00 becomes 53.00, adjusted 50.00 to 53.00 = +6%. The
    bars before ``start`` feed the rolling Sharpe and nothing else."""
    days = pd.bdate_range("2025-06-02", periods=40)
    first = days[30].date()
    frames = []
    for ticker, raw, adjusted, last in (
        ("PAID.US", 10.0, 9.5, 9.6),
        ("HALF.US", 100.0, 50.0, 53.0),
    ):
        close = [raw + i % 2 for i in range(30)] + [raw] * 9 + [last]
        adj = [adjusted + i % 2 for i in range(30)] + [adjusted] * 9 + [last]
        frames.append(
            pd.DataFrame(
                {"ticker": ticker, "date": [d.date() for d in days], "open": close, "high": close,
                 "low": close, "close": close, "adj_close": adj, "volume": 1_000}
            )
        )  # fmt: skip
    # stopped trading before the day asked for: no line, and never an error
    gone = frames[0].iloc[:20].assign(ticker="GONE.US")
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_prices(pd.concat([*frames, gone]))
    body = client.get(
        "/api/charts/compare",
        params={"tickers": "PAID.US,HALF.US,GONE.US", "start": first.isoformat(), "window": 20},
        headers=people["alice"]["headers"],
    ).json()
    paid, half = body["series"]
    assert body["start"] == first.isoformat() and body["missing"] == ["GONE.US"]
    assert paid["total_return"] == pytest.approx(9.6 / 9.5 - 1)
    assert half["total_return"] == pytest.approx(0.06)
    assert len(paid["points"]) == 10 and paid["points"][0]["value"] == 100.0
    assert paid["rolling_sharpe"][0]["time"] == first.isoformat()


# ---- leaderboard and tear sheets (13.6) ------------------------------------------


def _shadow_book(settings, strategy_id: str, values: list[float]) -> None:
    with SqliteState(settings.state.path) as state:
        tick = state.sql("SELECT id FROM tick_runs LIMIT 1")[0]["id"]
        state.execute("DELETE FROM shadow_portfolio_snapshots WHERE strategy_id = ?", [strategy_id])
        for i, v in enumerate(values):
            day = f"2026-02-{i + 2:02d}"
            state.execute(
                "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at,"
                " cash, positions_json, total_value) VALUES (?, ?, ?, ?, 0, '{}', ?)",
                [tick, strategy_id, day, f"{day}T21:00:00+00:00", v],
            )
        state.execute(
            "INSERT INTO shadow_decisions (tick_id, strategy_id, as_of, ticker, side, quantity,"
            " price, status, created_at) VALUES (?, ?, '2026-02-02', 'DOWN.US', 'buy', 10, 90,"
            " 'filled', '2026-02-02T21:00:00+00:00')",
            [tick, strategy_id],
        )


def _few_days_needed(settings) -> None:
    settings.golive.min_days = 5
    settings.golive.use_min_trl = False


def test_the_leaderboard_ranks_by_verdict_first(client, settings, people):
    _few_days_needed(settings)
    _shadow_book(settings, "bah_shadow", [10_000, 10_100, 10_050, 10_200, 10_300])
    _shadow_book(settings, "bah_active", [10_000, 9_900, 9_950, 9_800, 9_700])
    vic = people["vic"]["headers"]
    got = client.get("/api/strategies/leaderboard", headers=vic)
    assert got.status_code == 200, got.text
    board = got.json()
    rows = board["rows"]
    # An approved strategy has the better verdict, whatever the return says.
    assert board["sort"] == "verdict"
    assert [r["strategy_id"] for r in rows] == ["bah_active", "bah_shadow"]
    assert [r["rank"] for r in rows] == [1, 2]
    trial = rows[1]
    assert trial["paper"]["days"] == 5 and trial["paper"]["trades"] == 1
    assert trial["paper"]["total_return"] == pytest.approx(0.03)
    assert trial["paper"]["sharpe"] > 0 and trial["paper"]["max_drawdown"] < 0
    assert trial["golive_passed"] in (True, False)
    active = rows[0]
    assert active["status"] == "active" and active["book_trades"] >= 1
    assert active["live_since"] is not None
    assert (active["survival_passed"], active["survival_total"]) == (1, 1)

    def ranked(sort: str) -> tuple[str, list[str]]:
        out = client.get("/api/strategies/leaderboard", params={"sort": sort}, headers=vic).json()
        return out["sort"], [r["strategy_id"] for r in out["rows"]]

    assert ranked("drawdown") == ("drawdown", ["bah_shadow", "bah_active"])
    # No return and no ratio ranks (REQ-STRAT-INV-8, REQ-LEAD-LIB-3): older
    # clients that ask for one get the verdict order.
    assert ranked("return") == ("verdict", ["bah_active", "bah_shadow"])
    assert ranked("sharpe") == ("verdict", ["bah_active", "bah_shadow"])


def test_every_return_carries_its_source_period_and_trials(client, settings, people):
    """REQ-UX-DATA-5, REQ-STRAT-INV-8, REQ-STRAT-STATE-4 and 5."""
    _shadow_book(settings, "bah_shadow", [10_000, 10_100, 10_050])
    meta = settings.registry.artifacts_dir / "bah_shadow" / "meta.json"
    meta.write_text(json.dumps(json.loads(meta.read_text()) | {"n_trials_total": 12}))
    vic = people["vic"]["headers"]
    board = client.get("/api/strategies/leaderboard", headers=vic).json()
    sheet = client.get("/api/strategies/bah_shadow/tearsheet", headers=vic).json()
    books = client.get("/api/shadow/pnl", headers=vic).json()
    for rows in (board["rows"], [{**sheet, "strategy_id": "bah_shadow"}], books["items"]):
        figures = next(r["figures"] for r in rows if r["strategy_id"] == "bah_shadow")
        assert figures["source"] == "paper"
        assert (figures["first_day"], figures["as_of"]) == ("2026-02-02", "2026-02-04")
        assert figures["trials"] == 12
        assert (figures["too_early"], figures["days"]) == (True, 3)
        assert figures["min_days"] >= 63
        assert figures["stale"] is True


def test_one_broken_strategy_never_blanks_the_lists(client, settings, people):
    """REQ-STRAT-STATE-7: its row says so, and only an admin reads why."""
    _shadow_book(settings, "bah_shadow", [10_000, 10_100, 10_050])
    _shadow_book(settings, "bah_active", [10_000, 10_100, 10_050])
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE strategies SET class_path = 'gone:Gone' WHERE id = 'bah_shadow'")
        state.execute("UPDATE survival_reports SET metrics_json = 'broken'")  # bah_active's
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]
    for who, sees in ((alice, False), (ada, True)):
        got = client.get("/api/strategies/leaderboard", headers=who)
        assert got.status_code == 200, got.text
        rows = {r["strategy_id"]: r for r in got.json()["rows"]}
        assert set(rows) == {"bah_active", "bah_shadow"}
        for row in rows.values():
            assert row["figures"]["unavailable"] is True
            assert (row["figures"]["unavailable_detail"] is not None) is sees
            assert row["paper"]["total_return"] is None
    sheet = client.get("/api/strategies/bah_shadow/tearsheet", headers=alice)
    assert sheet.status_code == 200, sheet.text
    assert sheet.json()["figures"]["unavailable"] is True
    assert sheet.json()["figures"]["unavailable_detail"] is None
    assert sheet.json()["paper"]["total_return"] is None and sheet.json()["curve"] == []
    books = client.get("/api/shadow/pnl", headers=ada)
    assert books.status_code == 200, books.text
    assert books.json()["total"] == len(books.json()["items"]) == 2
    assert all(b["figures"]["unavailable"] for b in books.json()["items"])
    assert client.get("/api/strategies", headers=alice).json()["total"] == 2


def test_the_history_names_who_changed_it_and_what_stonks_did_alone(client, settings, people):
    """REQ-STRAT-AUD-3."""
    ada = people["ada"]
    reason = {"reason": "it stopped making sense"}
    moved = client.post("/api/strategies/bah_active/shadow", json=reason, headers=ada["headers"])
    assert moved.status_code == 200, moved.text
    with SqliteState(settings.state.path) as state:
        name = state.sql("SELECT display_name FROM users WHERE id = ?", [ada["id"]])[0][0]
        state.execute(
            "INSERT INTO status_changes (strategy_id, kind, from_status, to_status, actor, reason,"
            " override, created_at) VALUES ('bah_active', 'status', 'shadow', 'retired', 'system',"
            " 'quit rule', 0, '2026-03-21T10:00:00+00:00')"
        )
    got = client.get("/api/strategies/bah_active/history", headers=ada["headers"]).json()["items"]
    mine, auto = got[-2], got[-1]
    assert (mine["from_status"], mine["to_status"]) == ("active", "shadow")
    assert (mine["actor_name"], mine["automatic"]) == (name, False)
    assert mine["reason"] == reason["reason"] and mine["override"] is False
    assert (auto["actor_name"], auto["automatic"]) == (None, True)


def test_a_strategy_shows_the_lab_run_behind_it(client, settings, people):
    """REQ-STRAT-INV-4."""
    meta = settings.registry.artifacts_dir / "bah_shadow" / "meta.json"
    lab = {
        "lab_run_id": "lab_x",
        "n_trials_total": 12,
        "hypothesis": "Winners keep winning.",
        "premortem": "Momentum crashes.",
        "manifest": {"dataset": {"full_window": ["2020-01-02", "2024-12-31"]}},
    }
    meta.write_text(json.dumps(json.loads(meta.read_text()) | lab))
    vic = people["vic"]["headers"]
    got = client.get("/api/strategies/bah_shadow", headers=vic).json()["provenance"]
    assert got == {
        "lab_run_id": "lab_x",
        "trials": 12,
        "hypothesis": "Winners keep winning.",
        "premortem": "Momentum crashes.",
        "tested_from": "2020-01-02",
        "tested_to": "2024-12-31",
    }
    none = client.get("/api/strategies/bah_active", headers=vic).json()["provenance"]
    assert none["lab_run_id"] is None and none["trials"] is None


def test_a_tear_sheet_gathers_one_strategy(client, settings, people):
    _shadow_book(settings, "bah_shadow", [10_000, 10_100, 10_050, 10_200])
    got = client.get("/api/strategies/bah_shadow/tearsheet", headers=people["alice"]["headers"])
    assert got.status_code == 200, got.text
    sheet = got.json()
    assert sheet["strategy"]["id"] == "bah_shadow"
    assert len(sheet["curve"]) == 4 and sheet["paper"]["days"] == 4
    [month] = sheet["monthly_returns"]
    assert month["month"] == "2026-02" and month["value"] == pytest.approx(0.02)
    assert sheet["recent_trades"][0]["ticker"] == "DOWN.US"
    assert sheet["golive"]["strategy_id"] == "bah_shadow"
    assert client.get("/api/strategies/nope/tearsheet", headers=LEGACY).status_code == 404


# ---- risk limits (13.8) ----------------------------------------------------------


def test_your_risk_limits_tighten_the_system_policy(client, settings, people):
    alice = people["alice"]["headers"]
    first = client.get("/api/risk/limits", headers=alice).json()
    assert first["mine"] == {} and first["ignored"] == []
    assert first["effective"] == first["system"]

    saved = client.put(
        "/api/risk/limits",
        json={
            "limits": {"max_weight_per_ticker": 0.2, "max_open_positions": 8},
            "reason": "smaller bets",
        },
        headers=alice,
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["mine"] == {"max_open_positions": 8, "max_weight_per_ticker": 0.2}
    assert body["effective"]["max_weight_per_ticker"] == 0.2
    assert body["effective"]["max_open_positions"] == 8
    # Bob's limits are untouched.
    assert client.get("/api/risk/limits", headers=people["bob"]["headers"]).json()["mine"] == {}
    with SqliteState(settings.state.path) as state:
        audit = state.sql(
            "SELECT actor, details_json FROM audit_log WHERE action = 'user.risk_policy'"
        )
    assert len(audit) == 1
    # REQ-ACCT-SET-9: the reason is on the audit row, with the old and new limits
    details = json.loads(audit[0]["details_json"])
    assert details["reason"] == "smaller bets"
    assert details["from"] == {} and details["to"]["max_open_positions"] == 8
    assert audit[0]["actor"] == f"user:{people['alice']['id']}"
    no_reason = client.put(
        "/api/risk/limits", json={"limits": {"max_open_positions": 4}}, headers=alice
    )
    assert no_reason.status_code == 422

    bad = client.put(
        "/api/risk/limits",
        json={"limits": {"max_weight_per_ticker": 2}, "reason": "tighter"},
        headers=alice,
    )
    assert bad.status_code == 422
    unknown = client.put(
        "/api/risk/limits", json={"limits": {"nope": 1}, "reason": "tighter"}, headers=alice
    )
    assert unknown.status_code == 422
    vic = people["vic"]["headers"]
    assert (
        client.put(
            "/api/risk/limits", json={"limits": {}, "reason": "tighter"}, headers=vic
        ).status_code
        == 403
    )
    cleared = client.put(
        "/api/risk/limits", json={"limits": {}, "reason": "tighter"}, headers=alice
    ).json()
    assert cleared["mine"] == {}


def test_a_looser_limit_is_listed_as_ignored(client, settings, people):
    settings.production.risk.max_weight_per_ticker = 0.3
    alice = people["alice"]["headers"]
    body = client.put(
        "/api/risk/limits",
        json={"limits": {"max_weight_per_ticker": 0.5}, "reason": "tighter"},
        headers=alice,
    ).json()
    assert body["ignored"] == ["max_weight_per_ticker"]
    assert body["effective"]["max_weight_per_ticker"] == 0.3


# ---- exports (13.12) -------------------------------------------------------------


def test_portfolio_exports_are_csv_of_your_book(client, people):
    for kind in ("orders", "fills", "journal", "snapshots", "pnl"):
        got = client.get(f"/api/exports/{kind}", headers=LEGACY)
        assert got.status_code == 200, (kind, got.text)
        assert got.headers["content-type"].startswith("text/csv")
        disposition = got.headers["content-disposition"]
        assert disposition.startswith("attachment;") and f"stonks-{kind}-pf_default-" in disposition
        rows = _rows(got.text)
        assert rows, kind
    orders = _rows(client.get("/api/exports/orders", headers=LEGACY).text)
    assert orders[0]["ticker"] == "UP.US" and orders[0]["side"] == "buy"
    fills = _rows(client.get("/api/exports/fills", headers=LEGACY).text)
    assert float(fills[0]["price"]) > 0

    alice = people["alice"]["headers"]
    spy = client.get("/api/exports/orders", params={"portfolio_id": "pf_default"}, headers=alice)
    assert spy.status_code == 404
    none = client.get("/api/exports/orders", headers=alice)
    assert none.status_code == 404  # no portfolio yet


def test_lab_trials_export_needs_the_lab(client, settings, people):
    from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord

    with SqliteState(settings.state.path) as state:
        run_id = TrialLedger(state, settings.registry.artifacts_dir).record_run(
            LabRunSpec(
                strategy_class="stonks.strategies.examples.momentum:Momentum",
                hypothesis="=HYPERLINK()",
                premortem="x",
                tuner="grid",
                objective="sharpe",
                budget=2,
                seed=0,
                dataset={"universe": ["UP.US"]},
            ),
            [
                TrialRecord(trial_index=0, params={"lookback_days": 5}, score=0.4),
                TrialRecord(trial_index=1, params={"lookback_days": 9}, score=-0.1),
            ],
            verdict="fail",
        )
    alice = people["alice"]["headers"]
    got = client.get("/api/exports/lab-trials", params={"run_id": run_id}, headers=alice)
    assert got.status_code == 200, got.text
    rows = _rows(got.text)
    assert [r["trial_index"] for r in rows] == ["0", "1"]
    assert json.loads(rows[0]["params"]) == {"lookback_days": 5}
    assert rows[1]["score"] == "-0.1"  # numbers are never escaped
    everything = _rows(client.get("/api/exports/lab-trials", headers=alice).text)
    assert len(everything) == 2
    assert (
        client.get("/api/exports/lab-trials", headers=people["vic"]["headers"]).status_code == 403
    )


def test_exports_are_no_store_and_owner_only(client, people):
    """REQ-BOOKS-SEC-3: no cache keeps an export, and only the owner gets it."""
    alice = people["alice"]["headers"]
    for kind in ("orders", "fills", "journal", "snapshots", "pnl"):
        got = client.get(f"/api/exports/{kind}", headers=LEGACY)
        assert "no-store" in got.headers["cache-control"], kind
        spy = client.get(
            f"/api/exports/{kind}", params={"portfolio_id": "pf_default"}, headers=alice
        )
        assert spy.status_code == 404, kind
    trials = client.get("/api/exports/lab-trials", headers=alice)
    assert "no-store" in trials.headers["cache-control"]


def test_a_cut_export_says_so_in_its_name_and_headers(client, settings, people, monkeypatch):
    """REQ-BOOKS-X-14: a file cut by the row cap names the cut and the date
    range it holds, in the file name and in headers the console shows."""
    from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord

    with SqliteState(settings.state.path) as state:
        TrialLedger(state, settings.registry.artifacts_dir).record_run(
            LabRunSpec(
                strategy_class="stonks.strategies.examples.momentum:Momentum",
                hypothesis="h",
                premortem="x",
                tuner="grid",
                objective="sharpe",
                budget=2,
                seed=0,
                dataset={"universe": ["UP.US"]},
            ),
            [
                TrialRecord(trial_index=0, params={"lookback_days": 5}, score=0.4),
                TrialRecord(trial_index=1, params={"lookback_days": 9}, score=-0.1),
            ],
            verdict="fail",
        )
    alice = people["alice"]["headers"]
    uncut = client.get("/api/exports/lab-trials", headers=alice)
    assert len(_rows(uncut.text)) == 2
    assert "-cut-" not in uncut.headers["content-disposition"]
    assert "x-export-cut" not in uncut.headers
    monkeypatch.setattr("stonks.app.exports.MAX_EXPORT_ROWS", 1)
    got = client.get("/api/exports/lab-trials", headers=alice)
    assert len(_rows(got.text)) == 1
    first, last = got.headers["x-export-range"].split("/")
    assert first == last and len(first) == 10
    assert got.headers["x-export-cut"] == "1"
    assert f"-cut-{first}-to-{last}.csv" in got.headers["content-disposition"]


def test_paged_exports_keep_the_newest_rows_and_say_they_were_cut(monkeypatch):
    """REQ-BOOKS-X-14: the paged exports (orders, fills, journal, snapshots)."""
    from stonks.app.exports import ExportService

    monkeypatch.setattr("stonks.app.exports.MAX_EXPORT_ROWS", 3)
    newest_first = list(range(10, 0, -1))

    def fetch(limit: int, offset: int) -> list[int]:
        return newest_first[offset : offset + limit]

    assert ExportService._paged(fetch) == ([10, 9, 8], True)
    assert ExportService._paged(
        lambda limit, offset: fetch(limit, offset)[:3] if not offset else []
    ) == ([10, 9, 8], False)


def test_export_file_names_name_a_cut():
    from datetime import date

    from stonks.app.exports import filename

    day = date(2026, 12, 12)
    assert filename("fills", "pf", day) == "stonks-fills-pf-2026-12-12.csv"
    cut = filename("fills", "pf", day, cut=(date(2024, 1, 2), date(2026, 12, 11)))
    assert cut == "stonks-fills-pf-2026-12-12-cut-2024-01-02-to-2026-12-11.csv"


def test_csv_cells_that_look_like_formulas_are_escaped():
    from stonks.app.exports import filename, to_csv

    text = to_csv(["a", "b", "c"], [["=1+1", -2.5, {"k": [1]}], [None, True, "@x"]])
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[1] == ["'=1+1", "-2.5", '{"k": [1]}']
    assert rows[2] == ["", "true", "'@x"]
    assert filename("orders", 'pf "x"/y').startswith("stonks-orders-pf--x--y-")


def _instrument(settings, ticker: str, **cols) -> None:
    from stonks.store.lake import DuckDBLake

    names = ", ".join(cols)
    sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols)
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            f"INSERT INTO instruments (id, {names}) VALUES (?, {', '.join('?' * len(cols))})"
            f" ON CONFLICT (id) DO UPDATE SET {sets}",
            [ticker, *cols.values()],
        )


def test_a_chart_names_the_instrument_its_book_and_its_freshness(client, settings, people):
    """REQ-UNIV-MKT-5, MKT-8, MKT-10 and REQ-UX-COPY-9: the fills' book is
    paper or live in words, the newest bar is judged against the ticker's
    own last closed session, and the name comes with the ticker."""
    _instrument(settings, "UP.US", name="Up Corp", asset_class="equity")
    _instrument(settings, "DOWN.US", is_delisted=True, delisted_date="2021-06-30")
    body = client.get("/api/charts/UP.US", headers=LEGACY).json()
    assert body["name"] == "Up Corp"
    assert body["trading"] == "paper"
    assert body["delisted"] is False and body["delisted_on"] is None
    assert body["last_session"] is not None
    assert body["stale"] is (body["data_as_of"] < body["last_session"])
    # No portfolio, no book to name.
    assert (
        client.get("/api/charts/UP.US", headers=people["alice"]["headers"]).json()["trading"]
        is None
    )
    gone = client.get("/api/charts/DOWN.US", headers=LEGACY).json()
    assert gone["delisted"] is True and gone["delisted_on"] == "2021-06-30"
    assert gone["stale"] is False  # no new bars will come
    empty = client.get("/api/charts/NOPE.US", headers=LEGACY).json()
    assert empty["bars"] == [] and empty["stale"] is False and empty["name"] is None


def test_fetch_data_from_a_chart_needs_lab_run(client, people):
    """REQ-UNIV-MKT-10: "Fetch data" queues one ticker's fetch for people
    who can run the lab; a viewer gets a 403."""
    vic = client.post("/api/charts/NOPE.US/fetch", headers=people["vic"]["headers"])
    assert vic.status_code == 403
    got = client.post("/api/charts/nope.us/fetch", headers=people["alice"]["headers"])
    assert got.status_code == 202, got.text
    job = got.json()
    assert job["kind"] == "chart_fetch" and got.headers["Location"] == f"/api/jobs/{job['id']}"
    assert job["params"]["ticker"] == "NOPE.US"


def test_fetch_data_refuses_a_ticker_without_its_market(client, people):
    """REQ-UNIV-MKT-10: a ticker that does not name its market (``AAPL``
    instead of ``AAPL.US``) is a 422 and queues no vendor calls."""
    for bad in ("x", "AAPL", ".US", "AAPL."):
        got = client.post(f"/api/charts/{bad}/fetch", headers=people["alice"]["headers"])
        assert got.status_code == 422, (bad, got.text)
    jobs = client.get("/api/jobs", headers=people["alice"]["headers"]).json()
    items = jobs["items"] if isinstance(jobs, dict) else jobs
    assert not [j for j in items if j["kind"] == "chart_fetch"]


def test_a_strategy_with_the_same_rules_folds_under_the_one_above_it(client, settings, people):
    """REQ-LEAD-LIB-8 and REQ-LEAD-LIB-9 on the board every member reads."""
    from stonks.registry.store import StrategyRegistry
    from stonks.strategies.examples.buy_and_hold import BuyAndHold

    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        registry.register(
            BuyAndHold({"ticker": "DOWN.US", "allocation": 1.0}),
            reports=[],
            strategy_id="bah_copy",
        )
    vic = people["vic"]["headers"]
    board = client.get("/api/strategies/leaderboard", headers=vic).json()
    rows = {r["strategy_id"]: r for r in board["rows"]}
    order = [r["strategy_id"] for r in board["rows"]]
    lead, copy = sorted(("bah_shadow", "bah_copy"), key=order.index)
    assert rows[copy]["almost_same_as"] == {
        "strategy_id": lead,
        "reason": "same_rules",
        "correlation": None,
        "shared_days": None,
    }
    assert rows[lead]["almost_same_as"] is None
    assert rows["bah_active"]["almost_same_as"] is None
    record = board["track_record"]
    assert record["min_shown"] == 10 and record["shown"] is False
    assert record["held_up"] is None and record["finished"] >= 0
