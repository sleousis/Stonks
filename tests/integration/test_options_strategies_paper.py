"""An options strategy on paper, day by day (REQ-LEAD-OPT-1, -2, -3): the
real submit gate, tickets, reconciliation and risk rules run against a lake
of stored chains and a paper broker. Hermetic."""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.scope import Scope
from stonks.core.clock import FakeClock
from stonks.options.data.evidence import MIN_REAL_QUOTE_DAYS
from stonks.options.live import strategy_runs as runs
from stonks.options.live.book import replay
from stonks.options.live.evidence import MIN_PAPER_DAYS, evidence_of, record_backtest
from stonks.options.live.settings import OptionsLiveSettings
from stonks.options.live.strategies import run_option_strategies
from stonks.options.snapshot import snapshot_underlyings
from stonks.production.tickets import list_tickets
from stonks.store.lake import DuckDBLake
from tests.fixtures.option_chains import fill_lake, sessions

XYZ = "XYZ.US"
START = date(2026, 1, 5)
DAYS = sessions(START, date(2026, 2, 27))
#: Prices wander, so a limit at yesterday's mid is met on some days.
CLOSES = {d: round(100.0 + 3.0 * math.sin(i / 2.0), 2) for i, d in enumerate(DAYS)}
SPREAD = {"lookback": 21, "dte": 21, "roll_dte": 3}


@pytest.fixture(scope="module")
def lake_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("lake") / "lake.duckdb"
    with DuckDBLake(path) as lake:
        lake.migrate()
        fill_lake(lake, CLOSES)
    return path


@pytest.fixture
def lake(lake_file):
    with DuckDBLake(lake_file, read_only=True) as lake:
        yield lake


@pytest.fixture
def owner():
    return Scope(user_id="usr_owner", role="admin")


@pytest.fixture
def paper(state, owner):
    return PortfolioRepository(state).create(owner, name="Options paper", initial_cash=50_000.0).id


def evening(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 22, 30, tzinfo=UTC)


def run_day(state, lake, day, *, at=None, **settings):
    def no_broker(pid):
        raise AssertionError(f"a paper run never opens the broker of {pid}")

    return run_option_strategies(
        state,
        lake,
        no_broker,
        settings=OptionsLiveSettings(**settings),
        as_of=day,
        clock=FakeClock(at or evening(day)),
        publish=lambda event: pytest.fail("a paper run sends no notice"),
    )


def start(state, portfolio, strategy="vertical_spread", params=SPREAD, underlyings=(XYZ,)):
    return runs.start_run(
        state,
        portfolio,
        strategy,
        params,
        underlyings,
        actor="user:usr_owner",
        clock=FakeClock(evening(START - timedelta(days=1))),
    )


def test_a_strategy_runs_on_paper_through_an_expiry(state, lake, paper):
    run = start(state, paper)
    outcomes = [run_day(state, lake, day)[0] for day in DAYS]
    assert {o.status for o in outcomes} == {"ok"}, [o.reason for o in outcomes]

    tickets = list_tickets(state)
    # the same tickets as live, approved by the system because nothing is real
    assert tickets and {t.portfolio_id for t in tickets} == {paper}
    assert {t.hold for t in tickets} == {None}
    filled = [t for t in tickets if t.status == "filled"]
    assert filled, {t.status for t in tickets}
    # an order meets the next day's quotes, never the ones it was decided on (P12)
    for t in filled:
        [fill] = state.sql(
            "SELECT filled_at, price, fee FROM fills WHERE order_client_id = ?", [t.client_id]
        )
        nxt = DAYS[DAYS.index(t.as_of) + 1]
        assert str(fill["filled_at"]).startswith(nxt.isoformat())
        assert fill["price"] == pytest.approx(t.limit_price)
        assert fill["fee"] == pytest.approx(0.65 * t.quantity)
    # every leg order fills with its combo or not at all
    by_combo: dict[str, set[str]] = {}
    for t in tickets:
        by_combo.setdefault(t.order.decision_context["combo_id"], set()).add(t.status)
    assert all(len(s) == 1 for s in by_combo.values())

    opened = next(t for t in filled if t.order.decision_context["combo_effect"] == "open")
    assert opened.preview["max_loss"] > 0 and opened.preview["max_loss_currency"] == "USD"
    assert opened.preview["max_loss_eur"] == pytest.approx(
        opened.preview["max_loss"] / 1.10, abs=0.02
    )
    assert opened.preview["covered_by"] == "cash"
    assert opened.preview["option_strategy"] == "vertical_spread"

    # the book is stored each day, options at their contract value
    snaps = state.sql(
        "SELECT total_value, positions_json FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY as_of",
        [paper],
    )
    assert len(snaps) == len(DAYS)
    assert any(":C:" in k or ":P:" in k for s in snaps for k in json.loads(s["positions_json"]))
    assert all(45_000 < s["total_value"] < 55_000 for s in snaps)
    # the run stayed inside its worst loss: one spread at a time
    assert len(runs.run_days(state, run.id)) == len(DAYS)

    evidence = evidence_of(state, "usr_owner", run.fingerprint)
    done = {s.id: s.done for s in evidence.steps}
    assert done == {"backtest": False, "paper_days": True, "expiry": True}, evidence.steps
    record_test(state, "passed", days=250)
    assert evidence_of(state, "usr_owner", run.fingerprint).complete


def record_test(state, verdict, *, days):
    record_backtest(
        state,
        strategy="vertical_spread",
        params=SPREAD,
        underlyings=[XYZ],
        start=date(2025, 1, 2),
        end=date(2025, 12, 31),
        verdict=verdict,
        sources=["test_vendor"],
        real_quote_days=days,
        owner_id="usr_owner",
    )


def test_a_backtest_on_too_few_days_of_real_quotes_is_no_evidence(state, paper):
    """REQ-LEAD-OPT-2 with REQ-ADV-OPTDATA-12: a pass on a handful of days
    opens nothing, takes no earlier pass back, and a failure always counts."""
    mark = start(state, paper).fingerprint

    def backtest():
        return next(s for s in evidence_of(state, "usr_owner", mark).steps if s.id == "backtest")

    record_test(state, "passed", days=MIN_REAL_QUOTE_DAYS - 1)
    few = backtest()
    assert (few.done, few.code, few.have, few.need) == (False, "few_quotes", 59, 60)
    assert "59 of the 60 days of real quotes" in few.text
    record_test(state, "passed", days=MIN_REAL_QUOTE_DAYS)
    record_test(state, "passed", days=3)
    assert backtest().done
    record_test(state, "failed", days=3)
    assert backtest().code == "failed"


def test_the_evidence_is_the_traders_own_and_the_settings_own(state, lake, paper):
    run = start(state, paper)
    for day in DAYS[:3]:
        run_day(state, lake, day)
    mine = {s.id: s for s in evidence_of(state, "usr_owner", run.fingerprint).steps}
    assert (mine["paper_days"].have, mine["paper_days"].need) == (3, MIN_PAPER_DAYS)
    other = runs.fingerprint("vertical_spread", {**SPREAD, "dte": 30}, [XYZ])
    assert {s.id: s.have for s in evidence_of(state, "usr_owner", other).steps}["paper_days"] == 0
    theirs = {s.id: s.have for s in evidence_of(state, "usr_other", run.fingerprint).steps}
    assert theirs["paper_days"] == 0


def test_a_day_is_done_once(state, lake, paper):
    run = start(state, paper)
    run_day(state, lake, DAYS[0])
    before = len(list_tickets(state))
    [again] = run_day(state, lake, DAYS[0])
    assert again.status == "skipped"
    assert len(list_tickets(state)) == before and len(runs.run_days(state, run.id)) == 1


def test_a_day_without_stored_quotes_does_not_count(state, tmp_path, paper):
    with DuckDBLake(tmp_path / "gap.duckdb") as lake:
        lake.migrate()
        fill_lake(lake, {d: CLOSES[d] for d in DAYS[:3]}, chains_from=DAYS[1])
        run = start(state, paper)
        assert [run_day(state, lake, d)[0].status for d in DAYS[:3]] == ["no_quotes", "ok", "ok"]
    assert runs.run_days(state, run.id)[0].detail["reason"].startswith("no stored option quotes")
    steps = {s.id: s for s in evidence_of(state, "usr_owner", run.fingerprint).steps}
    assert steps["paper_days"].have == 2


def test_made_up_quotes_never_count(state, tmp_path, paper):
    with DuckDBLake(tmp_path / "made_up.duckdb") as lake:
        lake.migrate()
        fill_lake(lake, {d: CLOSES[d] for d in DAYS[:2]}, source="synthetic")
        run = start(state, paper)
        assert run_day(state, lake, DAYS[0])[0].status == "synthetic"
    steps = {s.id: s for s in evidence_of(state, "usr_owner", run.fingerprint).steps}
    assert steps["paper_days"].have == 0


def test_a_stopped_strategy_opens_nothing_more(state, lake, paper):
    run = start(state, paper)
    run_day(state, lake, DAYS[0])
    assert [t.status for t in list_tickets(state)] == ["approved", "approved"]
    runs.stop_run(state, run.id, actor="user:usr_owner", reason="enough")
    assert run_day(state, lake, DAYS[1]) == []
    # and an order still on its way is refused at the last look
    from stonks.options.live.submit_checks import option_refusals

    refused = option_refusals(state, paper, list_tickets(state))
    assert len(refused) == 2 and "has stopped" in next(iter(refused.values()))


def test_a_stopped_strategy_still_closes_what_it_holds(state, lake, paper):
    """The console says so when a trader stops one: nothing new opens, and
    what is open is closed before its expiry."""
    run = start(state, paper)
    days = iter(DAYS)
    for day in days:
        run_day(state, lake, day)
        if replay(state, paper, 0.0).options:
            break
    counted = len(runs.run_days(state, run.id))
    runs.stop_run(
        state, run.id, actor="user:usr_owner", reason="enough", clock=FakeClock(evening(day))
    )
    before = {t.client_id for t in list_tickets(state)}
    assert XYZ in snapshot_underlyings(state)  # its chains are still needed
    out = [o for day in days for o in run_day(state, lake, day)]
    assert replay(state, paper, 0.0).options == {}
    # it was looked after until the last position was gone, and no longer
    assert 0 < len(out) < len(DAYS) - counted and {o.status for o in out} == {"ok"}
    after = [t for t in list_tickets(state) if t.client_id not in before]
    assert after and {t.order.decision_context["combo_effect"] for t in after} == {"close"}
    # a day after the stop is no evidence for the strategy
    steps = {s.id: s for s in evidence_of(state, "usr_owner", run.fingerprint).steps}
    assert steps["paper_days"].have == counted and not steps["expiry"].done


@pytest.mark.parametrize(
    ("day", "at", "why"),
    [
        (DAYS[0], datetime(2026, 1, 5, 15, 0, tzinfo=UTC), "has not closed"),
        (date(2026, 1, 10), evening(date(2026, 1, 10)), "was closed"),
        (date(2026, 1, 2), evening(DAYS[0]), "before the strategy started"),
    ],
)
def test_only_a_closed_session_since_the_start_is_a_day(state, lake, paper, day, at, why):
    """A run by hand at noon must not use the day up, and days from before
    the start must not add up to a month of evidence in a minute."""
    run = start(state, paper)
    [out] = run_day(state, lake, day, at=at)
    assert out.status == "skipped" and why in str(out.reason)
    assert runs.run_days(state, run.id) == [] and list_tickets(state) == []


def test_the_risk_rules_of_the_live_path_apply(state, lake, paper):
    """The per position cap drops a put whose strike is most of the book."""
    start(state, paper, "cash_secured_put", {"dte": 21})
    [out] = run_day(state, lake, DAYS[0])
    assert out.tickets == 0 and any("max loss" in why for why in out.dropped.values())


def test_a_put_that_ends_in_the_money_delivers_its_shares_on_paper(state, tmp_path, paper):
    days = DAYS[:20]
    closes = {d: 100.0 if i < 3 else 80.0 for i, d in enumerate(days)}
    with DuckDBLake(tmp_path / "drop.duckdb") as lake:
        lake.migrate()
        fill_lake(lake, closes)
        start(state, paper, "cash_secured_put", {"dte": 7, "profit_take": 1.0, "roll_dte": 0})
        wide = {"max_loss_per_group": 1.0, "max_loss_total": 1.0, "collar_share": 1.0}
        for day in days:
            [out] = run_day(state, lake, day, **wide)
            assert out.status == "ok"
    kinds = {r["kind"] for r in state.sql("SELECT kind FROM option_events")}
    assert "assignment" in kinds
    shares = state.sql(
        "SELECT SUM(CASE o.side WHEN 'buy' THEN f.quantity ELSE -f.quantity END) AS n FROM fills f"
        " JOIN orders o ON o.client_id = f.order_client_id WHERE f.ticker = ?",
        [XYZ],
    )[0]["n"]
    assert shares and shares % 100 == 0


def test_a_covered_strategy_buys_its_shares_on_paper(state, lake, paper):
    start(state, paper, "covered_call", {"dte": 21})
    for day in DAYS[:7]:
        run_day(state, lake, day, max_loss_per_group=1.0, max_loss_total=1.0)
    first = list_tickets(state)
    bought = [t for t in first if t.ticker == XYZ]
    # the price rises for four days, so a limit at the last price waits its turn
    [filled] = [t for t in bought if t.status == "filled"]
    assert filled.quantity == 400 and {t.status for t in bought} == {"filled", "unfilled"}
    calls = [t for t in first if ":C:" in t.ticker]
    assert calls and calls[0].preview["covered_by"] == "shares"


def test_running_strategies_get_their_chains_stored(state, paper):
    assert XYZ not in snapshot_underlyings(state)
    start(state, paper)
    assert XYZ in snapshot_underlyings(state)


def test_one_strategy_per_portfolio_and_only_us_listings(state, paper):
    start(state, paper)
    with pytest.raises(runs.StrategyRunError, match="stop it first"):
        start(state, paper)
    with pytest.raises(runs.StrategyRunError, match="US listings only"):
        start(state, paper, underlyings=["SAP.XETRA"])
    with pytest.raises(runs.StrategyRunError, match="unknown options strategy"):
        start(state, paper, strategy="nope")
    with pytest.raises(runs.StrategyRunError, match="bad settings"):
        start(state, paper, params={"dte": 1})
