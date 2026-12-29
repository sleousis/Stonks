"""The trading run and approval tickets learn from the server how many books
trade real money (a portfolio at live_small or live_scale with an approve or
automatic follow), not only from the system broker. A paper system broker
with a live IBKR portfolio still moves real money."""

from __future__ import annotations

from tests.integration.app.live_books import live_book


def test_the_broker_info_counts_books_that_trade_real_money(client, settings, people):
    headers = people["ada"]["headers"]
    info = client.get("/api/brokers", headers=headers).json()
    assert info["kind"] == "simulated" and info["real_money_books"] == 0
    assert info["trades_real_money"] is False
    live_book(settings, people["alice"]["id"], stages=("broker_paper",))
    assert client.get("/api/brokers", headers=headers).json()["real_money_books"] == 0
    live_book(settings, people["bob"]["id"], stages=("broker_paper", "live_small"))
    info = client.get("/api/brokers", headers=headers).json()
    assert info["real_money_books"] == 1 and info["trades_real_money"] is True


def test_the_broker_info_names_the_ibkr_account_that_serves_the_default_book(
    client, settings, people
):
    """Alpaca's paper switch says nothing about an IBKR system broker."""
    from stonks.execution.brokers.ibkr.settings import IbkrGatewayConfig

    headers = people["ada"]["headers"]
    ibkr = settings.brokers.ibkr
    settings.brokers.kind = "ibkr"
    for mode, allow, live in (("paper", True, False), ("live", False, False), ("live", True, True)):
        ibkr.allow_live = allow
        ibkr.gateways = {
            "main": IbkrGatewayConfig(
                host="ib-gateway", port=1, mode=mode, portfolios=["pf_default"]
            )
        }
        info = client.get("/api/brokers", headers=headers).json()
        assert info["paper"] is not live and info["allow_live"] is allow, (mode, allow)
        assert info["trades_real_money"] is live, (mode, allow)


def test_the_approval_preview_counts_followers_at_real_money(client, settings, people):
    headers = people["ada"]["headers"]
    url = "/api/strategies/bah_active/golive"
    assert client.get(url, headers=headers).json()["real_money_books"] == 0
    live_book(settings, people["bob"]["id"], stages=("broker_paper", "live_small"),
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
    live_book(settings, people["bob"]["id"], stages=("broker_paper", "live_small"))
    live_book(settings, people["alice"]["id"], stages=("broker_paper",), mode="approve")
    live_book(settings, people["alice"]["id"], stages=(), mode="paper")
    live_book(settings, people["alice"]["id"], stages=(), mode="notify")

    seen = client.get(url, headers=people["ada"]["headers"]).json()["other_follows"]
    assert seen == [
        {"mode": "auto", "live": True, "portfolios": 1},
        {"mode": "approve", "live": False, "portfolios": 1},
        {"mode": "paper", "live": False, "portfolios": 2},
    ]
    bob = client.get(url, headers=people["bob"]["headers"]).json()["other_follows"]
    assert [(o["mode"], o["live"]) for o in bob] == [("approve", False), ("paper", False)]
