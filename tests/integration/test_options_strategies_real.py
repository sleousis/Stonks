"""An options strategy with real money, on a fake IB Gateway (REQ-LEAD-OPT-2
to -4): nothing opens before the evidence is complete, the worst loss is on
the ticket in euro, an EU retail account buys no option without a known
document, and every order waits for its trader. Hermetic."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.accounts.scope import Scope
from stonks.core.clock import FakeClock
from stonks.options.live import strategy_runs as runs
from stonks.options.live.approval import set_approval
from stonks.options.live.decide import StrategyDay
from stonks.options.live.documents import document_answer, record_document
from stonks.options.live.evidence import record_backtest
from stonks.options.live.settings import OptionsLiveSettings
from stonks.options.live.strategies import run_option_strategies
from stonks.production.submit import submit_tickets
from stonks.production.tickets import decide_tickets, list_tickets
from stonks.store.lake import DuckDBLake
from tests.fakes.ib_gateway import AAPL, FakeIbGateway, option
from tests.fixtures.option_chains import fill_lake, sessions
from tests.fixtures.option_evidence import write_evidence
from tests.integration.test_options_live_flow import (
    ACCOUNT,
    AS_OF,
    IN_WINDOW,
    PID,
    IbSnapshot,
    broker_for,
    snap,
)
from tests.integration.test_options_live_gate import promote_to

NAME = "AAPL.US"
OWNER = "user:usr_owner"
SPREAD = {"lookback": 21, "dte": 30, "roll_dte": 3}
DAYS = sessions(date(2026, 8, 3), AS_OF)
#: A steady rise, so the momentum spread buys calls.
CLOSES = {d: round(90.0 + 10.0 * i / (len(DAYS) - 1), 2) for i, d in enumerate(DAYS)}
#: Room for one spread in the 60,000 dollar test account.
ROOM = {"max_loss_per_group": 0.5, "max_loss_total": 1.0}


@pytest.fixture(scope="module")
def lake_file(tmp_path_factory):
    path = tmp_path_factory.mktemp("lake") / "lake.duckdb"
    with DuckDBLake(path) as lake:
        lake.migrate()
        fill_lake(lake, CLOSES, ticker=NAME, chains_from=AS_OF)
    return path


@pytest.fixture
def lake(lake_file):
    with DuckDBLake(lake_file, read_only=True) as lake:
        yield lake


@pytest.fixture
def book(state):
    """A live book of an EU retail client, with the level set."""
    promote_to(state, PID, "live_small")
    set_approval(state, PID, "spreads", actor=OWNER, reason="test")
    set_profile(state, AccountProfile(PID, "eu"), actor=OWNER)
    return state


def start(state, lake, *, leave_out: str = "", strategy="vertical_spread", params=SPREAD):
    """The run on the live book, and a gateway that quotes what it picks."""
    owner = Scope(user_id="usr_owner", role="admin")
    paper = PortfolioRepository(state).create(owner, name="Options paper", initial_cash=50_000.0).id
    began = FakeClock(IN_WINDOW - timedelta(days=60))
    tested = runs.start_run(state, paper, strategy, params, [NAME], actor=OWNER, clock=began)
    write_evidence(
        state,
        tested.id,
        paper,
        "usr_owner",
        strategy,
        dict(tested.params),
        [NAME],
        leave_out=leave_out,
    )
    run = runs.start_run(
        state, PID, strategy, params, [NAME], actor=OWNER, reason="tested", clock=began
    )
    return run, gateway(lake, run)


def gateway(lake, run) -> FakeIbGateway:
    day = StrategyDay.load(lake, run, AS_OF, paper=True, base_currency="USD")
    chain = {q.contract.contract_id: q for q in day.data.chains[(NAME, AS_OF)]}
    listed, quotes = [AAPL], {}
    for n, (_, q) in enumerate(sorted(chain.items())):
        c = q.contract
        right = "C" if c.right == "call" else "P"
        listed.append(option(5000 + n, "AAPL", c.expiry, right, c.strike))
        quotes[5000 + n] = snap(5000 + n, q.bid, q.ask, 0.4)
    gw = FakeIbGateway([ACCOUNT], contracts=tuple(listed))
    gw.set_values(NetLiquidation="60000", TotalCashValue="60000", AvailableFunds="60000")
    gw.snapshot_data[265598] = IbSnapshot(265598, 100.0, 99.95, 100.05, IN_WINDOW)
    gw.option_snapshot_data.update(quotes)
    return gw


def run_day(state, lake, gw, as_of=AS_OF, published=None):
    [out] = [
        o
        for o in run_option_strategies(
            state,
            lake,
            lambda pid: broker_for(state, gw),
            settings=OptionsLiveSettings(**ROOM),
            as_of=as_of,
            clock=FakeClock(IN_WINDOW - timedelta(hours=14)),
            publish=(published if published is not None else []).append,
        )
        if o.portfolio_id == PID
    ]
    return out


def submit(state, gw):
    return submit_tickets(
        state, lambda pid: broker_for(state, gw), clock=FakeClock(IN_WINDOW), portfolio_id=PID
    )


def approve(state):
    ids = [t.id for t in list_tickets(state) if t.portfolio_id == PID]
    decide_tickets(state, ids, approve=True, actor=OWNER, now=IN_WINDOW)
    return ids


def tickets(state):
    return sorted(
        (t for t in list_tickets(state) if t.portfolio_id == PID), key=lambda t: t.client_id
    )


@pytest.mark.parametrize(
    ("missing", "text"),
    [
        ("backtest", "no validated backtest"),
        ("paper_days", "19 of 20 trading days"),
        ("expiry", "not opened an option on paper"),
    ],
)
def test_nothing_real_opens_before_the_evidence_is_complete(book, lake, missing, text):
    _, gw = start(book, lake, leave_out=missing)
    record_document(book, PID, NAME, known=True, note="seen it", actor=OWNER)
    out = run_day(book, lake, gw)
    assert out.tickets == 0 and tickets(book) == [] and not gw.sent
    assert any("no real position yet" in w and text in w for w in out.dropped.values()), out


def test_an_eu_retail_account_buys_no_option_without_a_known_document(book, lake):
    _, gw = start(book, lake)
    out = run_day(book, lake, gw)
    assert out.tickets == 0
    assert any("no key information document is known" in w for w in out.dropped.values()), out


def test_a_us_account_needs_no_document(book, lake):
    set_profile(book, AccountProfile(PID, "us"), actor=OWNER)
    _, gw = start(book, lake)
    assert run_day(book, lake, gw).tickets == 2


def test_every_order_waits_and_shows_its_worst_loss_in_euro(book, lake):
    _, gw = start(book, lake)
    record_document(book, PID, NAME, known=True, note="in the order ticket", actor=OWNER)
    published: list = []
    out = run_day(book, lake, gw, published=published)
    assert (out.status, out.tickets) == ("ok", 2), out
    buy, sell = tickets(book)
    assert {buy.status, sell.status} == {"awaiting_approval"}
    assert [e.title for e in published if "waits" in e.title]
    for t in (buy, sell):
        assert t.preview["option_strategy"] == "vertical_spread"
        assert t.preview["covered_by"] == "cash"
        assert t.preview["max_loss_eur"] == pytest.approx(t.preview["max_loss"] / 1.10, abs=0.02)
    # the most a bought spread can lose is what it costs
    net = buy.preview["net_limit"]
    assert net > 0
    assert buy.preview["max_loss"] == pytest.approx(net * buy.quantity * 100, rel=0.01)
    assert not gw.sent

    approve(book)
    assert submit(book, gw).sent == 2
    contract, request = gw.sent[-1]
    assert contract.sec_type == "BAG" and len(gw.sent) == 1
    assert request.limit_price == pytest.approx(net)


def test_a_day_is_planned_once_and_never_while_an_order_waits(book, lake):
    _, gw = start(book, lake)
    record_document(book, PID, NAME, known=True, note="seen it", actor=OWNER)
    run_day(book, lake, gw)
    assert run_day(book, lake, gw).status == "skipped"
    assert len(tickets(book)) == 2


def test_a_strategy_stopped_overnight_sends_nothing(book, lake):
    run, gw = start(book, lake)
    record_document(book, PID, NAME, known=True, note="seen it", actor=OWNER)
    run_day(book, lake, gw)
    approve(book)
    runs.stop_run(book, run.id, actor=OWNER, reason="changed my mind")
    assert submit(book, gw).sent == 0 and not gw.sent
    assert {t.status for t in tickets(book)} == {"failed"}
    assert "has stopped" in str(tickets(book)[0].status_reason)


def test_a_newer_failed_backtest_stops_an_order_that_waited(book, lake):
    run, gw = start(book, lake)
    record_document(book, PID, NAME, known=True, note="seen it", actor=OWNER)
    run_day(book, lake, gw)
    approve(book)
    record_backtest(
        book,
        strategy=run.strategy,
        params=dict(run.params),
        underlyings=[NAME],
        start=date(2024, 1, 2),
        end=date(2026, 10, 1),
        verdict="failed",
        sources=["eodhd"],
        real_quote_days=250,
        owner_id="usr_owner",
    )
    assert submit(book, gw).sent == 0 and not gw.sent
    assert "newest backtest on real quotes failed" in str(tickets(book)[0].status_reason)


def test_the_brokers_own_refusal_is_remembered_for_the_next_day(book, lake):
    """REQ-LEAD-OPT-4: the trader said there is a document, the broker says
    no, and the next order is held back until the trader answers again."""
    _, gw = start(book, lake)
    said = FakeClock(IN_WINDOW - timedelta(hours=15))
    record_document(book, PID, NAME, known=True, note="I think so", actor=OWNER, clock=said)
    run_day(book, lake, gw)
    approve(book)
    gw.reject_next = (201, "Order rejected - reason: No KID available for this product")
    submit(book, gw)
    refused = document_answer(book, PID, NAME)
    assert (refused.status, refused.by) == ("refused", "broker")
    from stonks.options.live.documents import buy_refusal

    assert "the broker refused" in str(buy_refusal(book, PID, [NAME]))
    later = FakeClock(IN_WINDOW + timedelta(hours=1))
    record_document(
        book, PID, NAME, known=True, note="under Documents now", actor=OWNER, clock=later
    )
    assert buy_refusal(book, PID, [NAME]) is None


def test_the_two_passes_of_an_evening_keep_their_own_reasons(book, lake):
    """The expiry pass and the strategy pass run the same evening. Neither
    wipes why the other left an order out (REQ-ADV-OPTRISK-7)."""
    from stonks.portfolio.explain import TickerDecision
    from stonks.production.decisions import load_decisions, record_decisions

    record_decisions(
        book,
        tick_id=f"options:{AS_OF.isoformat()}",
        portfolio_id=PID,
        as_of=AS_OF,
        decisions=[TickerDecision(ticker="MSFT.US", step="risk_rule", outcome="kept_out")],
    )
    _, gw = start(book, lake)
    record_document(book, PID, NAME, known=True, note="seen it", actor=OWNER)
    run_day(book, lake, gw)
    assert "MSFT.US" in {d.decision.ticker for d in load_decisions(book, PID)}


def test_the_level_and_the_admin_switch_still_decide(book, lake):
    _, gw = start(book, lake)
    record_document(book, PID, NAME, known=True, note="seen it", actor=OWNER)
    set_approval(book, PID, "covered", actor=OWNER, reason="less")
    out = run_day(book, lake, gw)
    assert out.tickets == 0 and out.dropped, out
