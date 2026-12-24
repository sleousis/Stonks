"""The trading run and approval tickets learn from the server how many books
trade real money (a portfolio at live_small or live_scale with an approve or
automatic follow), not only from the system broker. A paper system broker
with a live IBKR portfolio still moves real money."""

from __future__ import annotations

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.store.state import SqliteState


def _live_book(settings, user_id: str, *, stages: tuple[str, ...], mode: str = "auto") -> str:
    from stonks.production.live.stages import change_stage

    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(Scope(user_id=user_id, role=Role.TRADER), name=f"Live {mode}", kind="broker")
            .id
        )
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode,"
            " created_at, updated_at) VALUES (?, ?, 'bah_active', ?, ?, 'x', 'x')",
            [f"sub_{pid}", user_id, pid, mode],
        )
        for stage in ("gateway_readonly", *stages):
            change_stage(state, pid, stage, actor="t", reason="setup",
                         gate_report={"target": stage, "passed": True})  # fmt: skip
    return pid


def test_the_broker_info_counts_books_that_trade_real_money(client, settings, people):
    headers = people["ada"]["headers"]
    info = client.get("/api/brokers", headers=headers).json()
    assert info["kind"] == "simulated" and info["real_money_books"] == 0
    _live_book(settings, people["alice"]["id"], stages=("broker_paper",))
    assert client.get("/api/brokers", headers=headers).json()["real_money_books"] == 0
    _live_book(settings, people["bob"]["id"], stages=("broker_paper", "live_small"))
    assert client.get("/api/brokers", headers=headers).json()["real_money_books"] == 1


def test_the_approval_preview_counts_followers_at_real_money(client, settings, people):
    headers = people["ada"]["headers"]
    url = "/api/strategies/bah_active/golive"
    assert client.get(url, headers=headers).json()["real_money_books"] == 0
    _live_book(settings, people["bob"]["id"], stages=("broker_paper", "live_small"),
               mode="approve")  # fmt: skip
    assert client.get(url, headers=headers).json()["real_money_books"] == 1


def test_the_approval_preview_counts_other_peoples_follows_by_mode_and_stamp(
    client, settings, people
):
    """REQ-STRAT-GATE-12: the ticket lists every portfolio that will trade
    the strategy. Other people's are counted, never named, and the caller's
    own are left to the caller's own list."""
    url = "/api/strategies/bah_active/golive"
    # the seeded default portfolio follows it on paper already
    before = client.get(url, headers=people["ada"]["headers"]).json()["other_follows"]
    assert before == [{"mode": "paper", "live": False, "portfolios": 1}]
    _live_book(settings, people["bob"]["id"], stages=("broker_paper", "live_small"))
    _live_book(settings, people["alice"]["id"], stages=("broker_paper",), mode="approve")
    _live_book(settings, people["alice"]["id"], stages=(), mode="paper")
    _live_book(settings, people["alice"]["id"], stages=(), mode="notify")

    seen = client.get(url, headers=people["ada"]["headers"]).json()["other_follows"]
    assert seen == [
        {"mode": "auto", "live": True, "portfolios": 1},
        {"mode": "approve", "live": False, "portfolios": 1},
        {"mode": "paper", "live": False, "portfolios": 2},
    ]
    bob = client.get(url, headers=people["bob"]["headers"]).json()["other_follows"]
    assert [(o["mode"], o["live"]) for o in bob] == [("approve", False), ("paper", False)]
