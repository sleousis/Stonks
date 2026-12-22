"""Strategy names people read (UX-27): views that carry a strategy id also
carry ``strategy_name``, a starter's plain title, so no page shows
``starter_trend`` where it could show "Starter: trend following"."""

from __future__ import annotations

from datetime import UTC, date, datetime

from stonks.app.leaderboard import LeaderboardRow, paper_figures
from stonks.app.operations import ShadowDecisionView, ShadowPnlSummary
from stonks.app.orders import OrderView
from stonks.app.strategy_figures import StrategyFigures
from stonks.app.strategy_names import strategy_title
from stonks.app.tick_summary import ShadowOutcomeView, TickSummary

TREND = "Starter: trend following"


def test_strategy_title_is_the_starter_title() -> None:
    assert strategy_title("starter_trend") == TREND


def test_strategy_title_is_none_for_other_strategies() -> None:
    assert strategy_title("bah_aaa") is None
    assert strategy_title(None) is None
    assert strategy_title("") is None


def _order(strategy_id: str | None) -> OrderView:
    return OrderView(
        mode="paper",
        live=False,
        client_id="c1",
        tick_id=None,
        strategy_id=strategy_id,
        ticker="SPY.US",
        side="buy",
        quantity=1,
        order_type="market",
        limit_price=None,
        status="filled",
        broker_order_id=None,
        created_at="2026-09-01",
        updated_at="2026-09-01",
    )


def test_order_view_serialises_the_strategy_name() -> None:
    assert _order("starter_trend").model_dump()["strategy_name"] == TREND
    assert _order("bah_aaa").model_dump()["strategy_name"] is None
    assert _order(None).model_dump()["strategy_name"] is None


def test_shadow_views_carry_the_strategy_name() -> None:
    summary = ShadowPnlSummary(
        strategy_id="starter_trend",
        status="shadow",
        days=1,
        first_day=None,
        latest_day=None,
        total_value=None,
        cumulative_return=None,
        max_drawdown=None,
    )
    decision = ShadowDecisionView(
        id=1,
        tick_id="t",
        strategy_id="starter_trend",
        as_of=date(2026, 9, 1),
        ticker="SPY.US",
        side="buy",
        quantity=1,
        price=None,
        status="filled",
        created_at=datetime(2026, 9, 1, tzinfo=UTC),
    )
    outcome = ShadowOutcomeView(strategy_id="starter_trend", status="ok")
    for view in (summary, decision, outcome):
        assert view.model_dump()["strategy_name"] == TREND


def test_leaderboard_row_carries_the_strategy_name() -> None:
    row = LeaderboardRow(
        rank=1,
        strategy_id="starter_momentum",
        class_path="x:Y",
        status="shadow",
        paper=paper_figures([], 0),
        figures=StrategyFigures(),
        book_trades=0,
        live_since=None,
        survival_passed=0,
        survival_total=0,
        golive_passed=None,
    )
    assert row.model_dump()["strategy_name"] == "Starter: momentum"


def test_tick_summary_names_the_winner_and_the_exit_strategy() -> None:
    summary = TickSummary(winner_strategy_id="starter_trend", exit_strategy_id="bah_aaa")
    dumped = summary.model_dump()
    assert dumped["winner_strategy_name"] == TREND
    assert dumped["exit_strategy_name"] is None


def test_journal_trades_name_their_sleeve() -> None:
    from stonks.app.journal import JournalTradeView

    fields = JournalTradeView.model_fields
    data = dict.fromkeys(fields)
    data.update(
        leg_id="l1",
        trade_id=1,
        ticker="SPY.US",
        side="long",
        sleeve="starter_trend",
        origin="strategy",
        source="stonks",
        entry_client_id="c1",
        entry_at=datetime(2026, 9, 1, tzinfo=UTC),
        quantity=1,
        entry_price=1,
        exit_price=1,
        multiplier=1,
        is_open=True,
        holding_days=0,
        pnl=0,
        return_pct=0,
        fees=0,
        dividends=0,
        currency="USD",
        tags=[],
        mistakes=[],
        series="paper",
    )
    assert JournalTradeView.model_validate(data).sleeve_name == TREND
    data["sleeve"] = "manual"
    assert JournalTradeView.model_validate(data).sleeve_name is None


def test_a_passed_strategy_name_is_replaced_by_the_derived_one() -> None:
    order = _order("bah_aaa").model_copy(update={}).model_dump() | {"strategy_name": "Fake"}
    assert OrderView.model_validate(order).strategy_name is None


def test_tick_result_names_the_winner() -> None:
    from stonks.app.ticks import TickResultView

    result = TickResultView(
        tick_id="t",
        status="done",
        winner_strategy_id="starter_trend",
        orders_placed=0,
        fills=0,
        dry_run=False,
    )
    assert result.winner_strategy_name == TREND


def test_display_name_humanises_every_id_like_the_console() -> None:
    from stonks.app.strategy_names import strategy_display_name

    assert strategy_display_name("starter_trend") == TREND
    assert strategy_display_name("etf_trend") == "ETF trend"
    assert strategy_display_name("momentum_0a1b2c3d") == "Momentum 0a1b"
    assert strategy_display_name("admin_trend_rule_e3001234", draft_name="Admin trend rule") == (
        "Admin trend rule"
    )
    assert strategy_display_name("momentum-v3") == "momentum-v3"
    # A ticker inside a snake_case id reads in capitals, as it is traded.
    assert strategy_display_name("bah_btc-usd") == "Bah BTC-USD"
    assert strategy_display_name("bah_btc-usd_0a1b2c3d") == "Bah BTC-USD 0a1b"


def test_names_come_from_the_draft_a_strategy_was_registered_from(tmp_path) -> None:
    from stonks.app.strategy_names import name_views, strategy_names
    from stonks.store.state import SqliteState

    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        state.execute(
            "INSERT INTO strategy_drafts (id, name, kind, spec_json, status,"
            " registered_strategy_id, created_at, updated_at)"
            " VALUES ('d1', 'Admin trend rule', 'rule', '{}', 'registered',"
            " 'admin_trend_rule_e3001234', '2026-01-01', '2026-01-01')"
        )
        names = strategy_names(state, ["admin_trend_rule_e3001234", "etf_trend", "starter_trend"])
        assert names == {
            "admin_trend_rule_e3001234": "Admin trend rule",
            "etf_trend": "ETF trend",
            "starter_trend": TREND,
        }
        views = name_views(state, [_order("admin_trend_rule_e3001234"), _order(None)])
    assert [v.strategy_name for v in views] == ["Admin trend rule", None]


def test_authors_name_who_made_each_strategy(tmp_path) -> None:
    """REQ-QUAL-COMP-6: the follow dialog names the author. A Studio
    draft's owner, who put a lab result on trial, the starter set, the
    first admin to change its status, or nobody on record. A trader who only
    approved it is not its author (Owner S10)."""
    from stonks.accounts import Role, UserRepository
    from stonks.app.strategy_access import record_author
    from stonks.app.strategy_names import STARTER_AUTHOR, strategy_authors
    from stonks.registry.store import StrategyRegistry
    from stonks.store.state import SqliteState

    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        users = UserRepository(state)
        dora = users.create(display_name="Dora", role=Role.TRADER, actor="t")
        lab = users.create(display_name="Lab Larry", role=Role.TRADER, actor="t")
        state.execute(
            "INSERT INTO strategy_drafts (id, name, kind, spec_json, status,"
            " registered_strategy_id, owner_id, created_at, updated_at)"
            " VALUES ('d1', 'Dora rule', 'rule', '{}', 'registered', 'dora_rule_e3001234', ?,"
            " '2026-01-01', '2026-01-01')",
            [dora.id],
        )
        ada = users.create(display_name="Ada", role=Role.ADMIN, actor="t")
        for sid in ("momo", "old", "approved", "orphan"):
            state.execute(
                "INSERT INTO strategies (id, class_path, params_json, status, created_at,"
                " updated_at) VALUES (?, 'm:C', '{}', 'shadow', '2026-01-01', '2026-01-01')",
                [sid],
            )
        record_author(StrategyRegistry(state, tmp_path / "artifacts"), "momo", lab.id)
        for sid, who in (("momo", ada), ("old", ada), ("approved", dora)):
            state.execute(
                "INSERT INTO status_changes (strategy_id, from_status, to_status, actor, reason,"
                " override, created_at) VALUES (?, 'shadow', 'active', ?, 'ok', 0, '2026-01-02')",
                [sid, f"user:{who.id}"],
            )
        authors = strategy_authors(
            state,
            ["dora_rule_e3001234", "starter_trend", "momo", "old", "approved", "orphan"],
        )
    assert authors == {
        "dora_rule_e3001234": "Dora",
        "starter_trend": STARTER_AUTHOR,
        "momo": "Lab Larry",
        "old": "Ada",
        "approved": None,
        "orphan": None,
    }
