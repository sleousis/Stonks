"""The daily ingest covers what people hold and follow, not only the
production universe (platform review 179)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from stonks.accounts import Role, UserRepository
from stonks.config import Settings
from stonks.notify import Notifier
from stonks.plans.store import create_plan, set_status
from stonks.plans.terms import MixTarget, PlanTerms
from stonks.scheduling.followed import with_followed
from stonks.scheduling.jobs import JobSpec, RunContext, ingest_universe
from stonks.scheduling.triggers import Fire, SessionTrigger
from stonks.store.state import SqliteState

DAY = date(2026, 9, 25)


class _Quiet(Notifier):
    def _send(self, n):  # pragma: no cover - never called here
        pass


@pytest.fixture
def settings(tmp_path) -> Settings:
    out = Settings(
        state={"path": tmp_path / "state.sqlite"}, production={"universe": ["AAPL.US", "MSFT.US"]}
    )
    with SqliteState(out.state.path) as state:
        state.migrate()
    return out


def _user(state: SqliteState, name: str) -> str:
    return (
        UserRepository(state)
        .create(display_name=name, role=Role.TRADER, actor="t", email=f"{name}@example.com")
        .id
    )


def _hold(state: SqliteState, portfolio_id: str, positions: dict[str, float]) -> None:
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status) VALUES (?, '2026-09-24T21:00:00', 'ok')",
        [f"t_{portfolio_id}"],
    )
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, taken_at, cash, positions_json, total_value,"
        " as_of, portfolio_id) VALUES (?, '2026-09-24T21:00:00+00:00', 0, ?, 0, '2026-09-24', ?)",
        [f"t_{portfolio_id}", json.dumps(positions), portfolio_id],
    )


def _watch(state: SqliteState, owner: str, name: str, tickers: list[str]) -> None:
    state.execute(
        "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, 'x', 'x')",
        [f"wl_{name}", owner, name, json.dumps(tickers)],
    )


def _alert(state: SqliteState, owner: str, ticker: str, *, enabled: bool = True) -> None:
    state.execute(
        "INSERT INTO price_alert_rules (id, owner_id, target_kind, ticker, condition, level,"
        " enabled, created_at, updated_at) VALUES (?, ?, 'ticker', ?, 'crosses_above', 1, ?,"
        " 'x', 'x')",
        [f"pal_{ticker}", owner, ticker, int(enabled)],
    )


def _ctx(settings: Settings, **params) -> RunContext:
    at = datetime(2026, 9, 25, 21, tzinfo=UTC)
    return RunContext(
        spec=JobSpec("ingest_prices", "ingest_prices", SessionTrigger("XNYS"), params=params),
        fire=Fire(at, DAY, DAY.isoformat()),
        run_id="srun_f",
        now=at,
        settings=settings,
        notifier=_Quiet(),
    )


def test_prices_cover_the_universe_then_held_then_alerts_then_watched(settings):
    with SqliteState(settings.state.path) as state:
        ann = _user(state, "ann")
        _hold(state, "pf_default", {"VOD.LSE": 3, "MSFT.US": 1, "SOLD.US": 0})
        _watch(state, ann, "mine", ["NVDA.US", "VOD.LSE"])
        _alert(state, ann, "TSLA.US")
        _alert(state, ann, "OFF.US", enabled=False)
    ctx = _ctx(settings)
    assert ingest_universe(ctx, watched=True) == [
        "AAPL.US", "MSFT.US", "VOD.LSE", "TSLA.US", "NVDA.US",
    ]  # fmt: skip
    # Splits and dividends matter for what is held, not for a watchlist.
    assert ingest_universe(ctx) == ["AAPL.US", "MSFT.US", "VOD.LSE"]


def test_a_held_option_counts_as_its_underlying(settings):
    with SqliteState(settings.state.path) as state:
        _hold(state, "pf_default", {"KO.US:2026-12-18:C:70": 1})
    assert ingest_universe(_ctx(settings))[-1] == "KO.US"


def _plan(state: SqliteState, owner: str, *tickers: str, status: str = "active") -> None:
    terms = PlanTerms(
        amount=100,
        currency="USD",
        cadence="monthly",
        first_date=date(2026, 10, 1),
        target=MixTarget(weights={t: 1 / len(tickers) for t in tickers}),
    )
    plan = create_plan(
        state,
        owner_id=owner,
        portfolio_id="pf_default",
        terms=terms,
        actor=f"user:{owner}",
        today=date(2026, 9, 1),
    )
    if status == "ended":
        set_status(state, plan.id, "end", actor=f"user:{owner}", today=date(2026, 9, 2))


def test_the_tickers_a_plan_buys_get_a_close_before_it_buys_them(settings):
    """A plan's fund may be in no universe and held by nobody yet. Its first
    date still needs the day's price (REQ-LEAD-PLAN-2), and its splits."""
    with SqliteState(settings.state.path) as state:
        ann = _user(state, "ann")
        _plan(state, ann, "DONE.US", status="ended")
        _plan(state, ann, "VWCE.XETRA", "MSFT.US")
        _hold(state, "pf_default", {"VOD.LSE": 3})
    expected = ["AAPL.US", "MSFT.US", "VOD.LSE", "VWCE.XETRA"]
    assert ingest_universe(_ctx(settings)) == expected
    assert ingest_universe(_ctx(settings, max_watched=0), watched=True) == expected


def test_a_job_with_its_own_tickers_covers_only_those(settings):
    with SqliteState(settings.state.path) as state:
        _hold(state, "pf_default", {"VOD.LSE": 3})
    ctx = _ctx(settings, tickers=["BTC-USD.CC"])
    assert ingest_universe(ctx, watched=True) == ["BTC-USD.CC"]


def test_archived_portfolios_and_closed_accounts_add_nothing(settings):
    with SqliteState(settings.state.path) as state:
        bob = _user(state, "bob")
        _watch(state, bob, "his", ["GONE.US"])
        _alert(state, bob, "GONE2.US")
        _hold(state, "pf_default", {"VOD.LSE": 3})
        state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [bob])
        state.execute("UPDATE portfolios SET status = 'archived' WHERE id = 'pf_default'")
    assert ingest_universe(_ctx(settings), watched=True) == ["AAPL.US", "MSFT.US"]


def test_a_whole_index_on_a_watchlist_never_pushes_out_short_lists(settings):
    """The tick waits for the price ingest, so what is only watched is capped.
    What is held never is."""
    with SqliteState(settings.state.path) as state:
        ann, bob = _user(state, "ann"), _user(state, "bob")
        _watch(state, ann, "index", [f"I{i}.US" for i in range(50)])
        _watch(state, bob, "short", ["NVDA.US"])
        _hold(state, "pf_default", {f"H{i}.US": 1 for i in range(8)})
    out = ingest_universe(_ctx(settings, max_watched=5), watched=True)
    assert len(out) == 2 + 8 + 5
    assert out[10] == "NVDA.US"
    assert ingest_universe(_ctx(settings, max_watched=0), watched=True) == out[:10]
    # An ingest refuses more tickers than its limit, which would leave the
    # universe without prices too: what is added stops there, held first.
    settings.ingest.requests.max_tickers = 9
    assert ingest_universe(_ctx(settings), watched=True) == out[:9]
    settings.ingest.requests.max_tickers = 1
    assert ingest_universe(_ctx(settings), watched=True) == ["AAPL.US", "MSFT.US"]


def test_an_unreadable_state_database_leaves_the_universe(tmp_path):
    missing = tmp_path / "none.sqlite"
    assert with_followed(["A.US"], missing, DAY, limit=9, max_watched=5) == ["A.US"]
    assert not missing.exists()
    broken = tmp_path / "broken.sqlite"
    broken.write_bytes(b"not a database, only some bytes" * 50)
    assert with_followed(["A.US"], broken, DAY, limit=9, max_watched=5) == ["A.US"]
