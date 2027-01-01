"""Manual orders through the REST API (roadmap 20.1): ownership, roles,
idempotency, halts, refusals with the risk rules' adjustments, and the
second factor for real money."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope
from stonks.app.manual_orders import ManualOrdersService
from stonks.execution.brokers.base import (
    BookLevel,
    BrokerUnavailableError,
    LiveAccountState,
    MarginPreview,
    OrderBook,
    Quote,
)
from stonks.store.state import SqliteState
from tests.integration.app.stepup import allow_step_up
from tests.unit.test_manual_orders import WorkingBroker

NOW = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


@pytest.fixture
def brokers():
    return {}


@pytest.fixture(autouse=True)
def _clock(app, brokers):
    services = app.state.services
    services.manual_orders = ManualOrdersService(
        services.context, clock=lambda: NOW, brokers=lambda p: brokers[p.id]
    )


def _book(settings, user_id: str, name: str = "Book", kind: str = "simulated") -> str:
    with SqliteState(settings.state.path) as state:
        return (
            PortfolioRepository(state)
            .create(
                Scope(user_id=user_id, role=Role.TRADER),
                name=name,
                kind=kind,  # type: ignore[arg-type]
                initial_cash=10_000.0,
            )
            .id
        )


def _body(pid: str, **kw):
    return {
        "portfolio_id": pid,
        "ticker": "UP.US",
        "side": "buy",
        "quantity": 5,
        "reason": "my own idea",
    } | kw


def test_trader_places_a_manual_order_that_fills(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    r = client.post("/api/orders/manual", json=_body(pid, client_id="a1"), headers=alice["headers"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "filled" and out["live"] is False
    assert out["filled_quantity"] == 5  # REQ-EXEC-ORD-10
    assert out["client_id"] == f"manual:{pid}:a1"
    again = client.post(
        "/api/orders/manual", json=_body(pid, client_id="a1"), headers=alice["headers"]
    )
    assert again.json()["duplicate"] is True
    orders = client.get(
        "/api/orders", params={"portfolio_id": pid, "origin": "manual"}, headers=alice["headers"]
    ).json()
    assert orders["total"] == 1
    item = orders["items"][0]
    assert item["origin"] == "manual" and item["manual_reason"] == "my own idea"
    assert item["placed_by"] == f"user:{alice['id']}" and item["strategy_id"] is None


def test_preview_places_nothing(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    r = client.post("/api/orders/manual/preview", json=_body(pid), headers=alice["headers"])
    assert r.status_code == 200 and r.json()["status"] == "preview"
    assert r.json()["filled_quantity"] == 0
    # Every ticket shows the cost model's estimate, paper included (REQ-UX-MONEY-8).
    costs = r.json()["estimated_costs"]
    assert costs is not None and costs["total"] >= 0
    assert costs["total"] == pytest.approx(costs["spread_and_impact"] + costs["fees"])
    assert (
        client.get("/api/orders", params={"portfolio_id": pid}, headers=alice["headers"]).json()[
            "total"
        ]
        == 0
    )


def test_viewer_is_refused(client, people, settings):
    vic = people["vic"]
    r = client.post("/api/orders/manual", json=_body("pf_default"), headers=vic["headers"])
    assert r.status_code == 403


def test_someone_elses_portfolio_is_not_found(client, people, settings):
    pid = _book(settings, people["alice"]["id"])
    for who in ("bob", "ada"):
        r = client.post("/api/orders/manual", json=_body(pid), headers=people[who]["headers"])
        assert r.status_code == 404, who


def test_kill_switch_refuses(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    kill = client.post(
        "/api/halts/kill",
        json={"scope": "portfolio", "portfolio_id": pid, "reason": "stop"},
        headers=alice["headers"],
    )
    assert kill.status_code in (200, 201), kill.text
    r = client.post("/api/orders/manual", json=_body(pid), headers=alice["headers"])
    assert r.status_code == 409 and r.json()["code"] == "order_refused"
    assert "halted" in r.json()["detail"]
    # REQ-API-WRITE-7: the problem body names the halt that refused it
    assert r.json()["halt"] == {
        "id": kill.json()["id"],
        "kind": "kill",
        "scope": "portfolio",
        "portfolio_id": pid,
        "halt": "all",
    }


def test_a_user_kill_switch_names_its_scope_in_the_refusal(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    kill = client.post(
        "/api/halts/kill", json={"scope": "user", "reason": "away"}, headers=alice["headers"]
    )
    assert kill.status_code in (200, 201), kill.text
    r = client.post("/api/orders/manual", json=_body(pid), headers=alice["headers"])
    assert r.status_code == 409
    halt = r.json()["halt"]
    assert (halt["id"], halt["scope"], halt["user_id"]) == (kill.json()["id"], "user", alice["id"])


def test_risk_refusal_lists_the_adjustments(client, people, settings):
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(
                Scope(user_id=alice["id"], role=Role.TRADER),
                name="Capped",
                initial_cash=10_000.0,
                risk_policy={"max_weight_per_ticker": 0.01},
            )
            .id
        )
    r = client.post("/api/orders/manual", json=_body(pid), headers=alice["headers"])
    assert r.status_code == 409
    body = r.json()
    assert body["code"] == "order_refused" and body["risk_adjustments"][0]["rule"]
    ok = client.post(
        "/api/orders/manual", json=_body(pid, allow_reduce=True), headers=alice["headers"]
    )
    assert ok.status_code == 200 and ok.json()["quantity"] < 5


def test_limit_order_needs_a_price(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    r = client.post(
        "/api/orders/manual", json=_body(pid, order_type="limit"), headers=alice["headers"]
    )
    assert r.status_code == 422


def test_real_money_needs_a_fresh_second_factor(app, client, people, settings, brokers):
    alice = people["alice"]
    pid = _book(settings, alice["id"], name="Live", kind="broker")
    brokers[pid] = WorkingBroker()
    body = _body(pid, order_type="limit", limit_price=95.0)
    r = client.post("/api/orders/manual", json=body, headers=alice["headers"])
    assert r.status_code == 403 and r.json()["code"] == "step_up_required"
    # a preview cannot trade, so it needs no second factor
    preview = client.post("/api/orders/manual/preview", json=body, headers=alice["headers"])
    assert preview.status_code == 200 and preview.json()["live"] is True
    allow_step_up(app)
    placed = client.post("/api/orders/manual", json=body, headers=alice["headers"])
    assert placed.status_code == 200, placed.text
    out = placed.json()
    assert out["status"] == "pending" and out["live"] is True
    changed = client.post(
        f"/api/orders/{out['client_id']}/change",
        json={"portfolio_id": pid, "quantity": 3, "reason": "smaller"},
        headers=alice["headers"],
    )
    assert changed.status_code == 200, changed.text
    new_id = changed.json()["client_id"]
    assert new_id == f"{out['client_id']}.r1"
    cancelled = client.post(
        f"/api/orders/{new_id}/cancel",
        json={"portfolio_id": pid, "reason": "done"},
        headers=alice["headers"],
    )
    assert cancelled.status_code == 200 and cancelled.json()["cancelled"] is True


class ClosingBroker(WorkingBroker):
    """Counts closes: an IBKR broker holds the API's client id until closed."""

    def __init__(self) -> None:
        super().__init__()
        self.closes = 0

    def close(self) -> None:
        self.closes += 1


def test_each_request_closes_the_broker_it_opened(app, client, people, settings, brokers):
    """Roadmap 19.17: the next request can open the API's client id again."""
    alice = people["alice"]
    pid = _book(settings, alice["id"], name="Live", kind="broker")
    broker = brokers[pid] = ClosingBroker()
    allow_step_up(app)
    body = _body(pid, order_type="limit", limit_price=95.0)
    client.post("/api/orders/manual/preview", json=body, headers=alice["headers"])
    assert broker.closes == 1
    out = client.post("/api/orders/manual", json=body, headers=alice["headers"]).json()
    assert broker.closes == 2
    changed = client.post(
        f"/api/orders/{out['client_id']}/change",
        json={"portfolio_id": pid, "quantity": 3, "reason": "smaller"},
        headers=alice["headers"],
    ).json()
    assert broker.closes == 3
    client.post(
        f"/api/orders/{changed['client_id']}/cancel",
        json={"portfolio_id": pid, "reason": "done"},
        headers=alice["headers"],
    )
    assert broker.closes == 4


def test_cancel_of_a_filled_order_is_a_conflict(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    placed = client.post("/api/orders/manual", json=_body(pid), headers=alice["headers"]).json()
    r = client.post(
        f"/api/orders/{placed['client_id']}/cancel",
        json={"portfolio_id": pid, "reason": "late"},
        headers=alice["headers"],
    )
    assert r.status_code == 409


def test_bob_cannot_cancel_alices_order(client, people, settings):
    alice, bob = people["alice"], people["bob"]
    pid = _book(settings, alice["id"])
    placed = client.post("/api/orders/manual", json=_body(pid), headers=alice["headers"]).json()
    r = client.post(
        f"/api/orders/{placed['client_id']}/cancel",
        json={"portfolio_id": pid, "reason": "mine now"},
        headers=bob["headers"],
    )
    assert r.status_code == 404


def test_plan_sizes_an_entry_and_the_order_keeps_its_stop(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    plan = client.post(
        "/api/orders/manual/plan",
        json={
            "portfolio_id": pid,
            "ticker": "UP.US",
            "side": "buy",
            "stop_price": 180.0,
            "target_price": 260.0,
            "risk_percent": 1.0,
        },
        headers=alice["headers"],
    )
    assert plan.status_code == 200, plan.text
    got = plan.json()
    # a paper book trades fractions, as its strategies do
    assert got["quantity"] == pytest.approx(got["risk_budget"] / got["risk_per_share"], abs=1e-6)
    assert got["risk_amount"] <= got["risk_budget"] + 1e-6
    assert got["entry_is_close"] is True and got["reward_risk"] > 0
    bad = client.post(
        "/api/orders/manual/plan",
        json={"portfolio_id": pid, "ticker": "UP.US", "side": "buy", "stop_price": 180.0},
        headers=alice["headers"],
    )
    assert bad.status_code == 422
    r = client.post(
        "/api/orders/manual",
        json=_body(pid, quantity=got["quantity"], stop_price=180.0, target_price=260.0),
        headers=alice["headers"],
    )
    assert r.status_code == 200, r.text
    assert r.json()["stop_price"] == 180.0 and r.json()["reward_risk"] > 0
    wrong = client.post(
        "/api/orders/manual/preview", json=_body(pid, stop_price=1e6), headers=alice["headers"]
    )
    assert wrong.status_code == 409 and "below the entry" in wrong.json()["detail"]
    viewer = client.post(
        "/api/orders/manual/plan",
        json={"ticker": "UP.US", "side": "buy", "stop_price": 1.0, "risk_amount": 5.0},
        headers=people["vic"]["headers"],
    )
    assert viewer.status_code == 403


def test_pre14_a_large_order_answers_409_with_the_amount_to_type(client, people, settings):
    """REQ-PORT-PRE-14: above 10% of equity the API asks for the amount,
    in the portfolio currency, and places the order once it is typed."""
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    big = _body(pid, quantity=20)  # 20 shares, well above 10% of a 10,000 book
    preview = client.post("/api/orders/manual/preview", json=big, headers=alice["headers"]).json()
    amount = 20 * preview["reference_price"]
    assert amount > 1_000.0
    large = preview["large_order"]
    assert large["notional"] == pytest.approx(amount) and large["currency"] == "USD"
    r = client.post("/api/orders/manual", json=big, headers=alice["headers"])
    assert r.status_code == 409, r.text
    problem = r.json()
    assert problem["code"] == "large_order_unconfirmed"
    assert problem["large_order"]["notional"] == pytest.approx(amount)
    ok = client.post(
        "/api/orders/manual", json=big | {"confirm_amount": amount}, headers=alice["headers"]
    )
    assert ok.status_code == 200 and ok.json()["status"] == "filled"


def test_a_stale_price_is_refused_with_its_date_on_the_ticker(app, client, people, settings):
    # REQ-EXEC-MAN-16: the lake's closes end on 2026-04-01. Three weeks on
    # the order is refused, and the refusal names that date and the field.
    services = app.state.services
    services.manual_orders = ManualOrdersService(
        services.context, clock=lambda: datetime(2026, 4, 22, 15, 0, tzinfo=UTC)
    )
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    r = client.post("/api/orders/manual/preview", json=_body(pid), headers=alice["headers"])
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["code"] == "order_refused" and body["field"] == "ticker"
    assert "2026-04-01" in body["detail"] and "UP.US" in body["detail"]
    unknown = client.post(
        "/api/orders/manual/preview", json=_body(pid, ticker="NOPE.US"), headers=alice["headers"]
    )
    assert unknown.status_code == 409 and unknown.json()["field"] == "ticker"
    assert "no price for NOPE.US" in unknown.json()["detail"]


def test_another_owners_orders_read_as_missing_everywhere(client, people, settings):
    # REQ-EXEC-MAN-17: place, change, cancel and read on Alice's book answer
    # 404 to Bob and to an admin, with the same words as a portfolio that
    # does not exist, so nothing tells them it does.
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    placed = client.post(
        "/api/orders/manual",
        json=_body(pid, order_type="limit", limit_price=50.0),
        headers=alice["headers"],
    )
    assert placed.status_code == 200, placed.text
    cid = placed.json()["client_id"]

    def calls(book: str):
        return {
            "place": ("post", "/api/orders/manual", _body(book)),
            "preview": ("post", "/api/orders/manual/preview", _body(book)),
            "change": (
                "post",
                f"/api/orders/{cid}/change",
                {"portfolio_id": book, "quantity": 2, "reason": "smaller"},
            ),
            "cancel": (
                "post",
                f"/api/orders/{cid}/cancel",
                {"portfolio_id": book, "reason": "mine now"},
            ),
            "list": ("get", f"/api/orders?portfolio_id={book}", None),
            "fills": ("get", f"/api/orders/fills?portfolio_id={book}", None),
        }

    for who in ("bob", "ada"):
        headers = people[who]["headers"]
        theirs, missing = calls(pid), calls("pf_doesnotexist")
        for name, (method, url, body) in theirs.items():
            r = (
                getattr(client, method)(url, json=body, headers=headers)
                if body
                else (getattr(client, method)(url, headers=headers))
            )
            m_method, m_url, m_body = missing[name]
            m = (
                getattr(client, m_method)(m_url, json=m_body, headers=headers)
                if m_body
                else (getattr(client, m_method)(m_url, headers=headers))
            )
            assert r.status_code == 404, (who, name, r.text)
            assert m.status_code == 404, (who, name, m.text)
            same = r.json()["detail"].replace(pid, "X")
            assert same == m.json()["detail"].replace("pf_doesnotexist", "X"), (who, name)
            assert r.json()["title"] == m.json()["title"]

    # Bob naming his own book with Alice's order id finds nothing to change.
    bob_book = _book(settings, people["bob"]["id"], name="Bob's")
    r = client.post(
        f"/api/orders/{cid}/change",
        json={"portfolio_id": bob_book, "quantity": 2, "reason": "smaller"},
        headers=people["bob"]["headers"],
    )
    assert r.status_code == 404
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT status, quantity FROM orders WHERE client_id = ?", [cid])
    assert row["status"] == placed.json()["status"] and row["quantity"] == 5


def test_pre11_a_trader_lets_one_own_blocked_order_through_once(app, client, people, settings):
    """REQ-PORT-PRE-11 (Owner S10): the portfolio's own trader grants the
    override in a stepped-up session, for one order, and the limit stays as
    it was. A token cannot, and nobody reaches another person's portfolio,
    admins included."""
    alice, ada, bob = people["alice"], people["ada"], people["bob"]
    with SqliteState(settings.state.path) as state:
        pid = (
            PortfolioRepository(state)
            .create(
                Scope(user_id=alice["id"], role=Role.TRADER),
                name="Capped",
                initial_cash=10_000.0,
                risk_policy={"max_weight_per_ticker": 0.01},
            )
            .id
        )
    grant = {
        "portfolio_id": pid,
        "ticker": "UP.US",
        "side": "buy",
        "max_quantity": 5,
        "rule": "max_weight_per_ticker",
        "reason": "known rebalance",
    }
    url = "/api/orders/manual/overrides"
    assert client.post(url, json=grant, headers=alice["headers"]).status_code == 403
    allow_step_up(app)
    assert client.post(url, json=grant, headers=ada["headers"]).status_code == 404
    assert client.post(url, json=grant, headers=bob["headers"]).status_code == 404
    assert client.post(url, json=grant, headers=people["vic"]["headers"]).status_code == 403
    bad = client.post(url, json=grant | {"rule": "cash_buffer"}, headers=alice["headers"])
    assert bad.status_code == 422 and "cannot be overridden" in bad.text
    r = client.post(url, json=grant, headers=alice["headers"])
    assert r.status_code == 200, r.text
    override = r.json()
    assert override["granted_by"] == f"user:{alice['id']}" and override["used_at"] is None

    placed = client.post(
        "/api/orders/manual",
        json=_body(pid, override_id=override["id"]),
        headers=alice["headers"],
    )
    assert placed.status_code == 200, placed.text
    assert placed.json()["quantity"] == 5
    again = client.post(
        "/api/orders/manual",
        json=_body(pid, override_id=override["id"]),
        headers=alice["headers"],
    )
    assert again.status_code == 409 and "already used" in again.text
    with SqliteState(settings.state.path) as state:
        policy = state.sql("SELECT risk_policy_json FROM portfolios WHERE id = ?", [pid])
        audit = state.sql(
            "SELECT action FROM audit_log WHERE target_id = ? ORDER BY id", [override["id"]]
        )
    assert '"max_weight_per_ticker": 0.01' in policy[0]["risk_policy_json"]
    assert [a["action"] for a in audit] == ["order.override.grant", "order.override.use"]


def test_man13_a_stop_order_through_the_api(app, client, people, settings, brokers):
    """REQ-EXEC-MAN-13: a stop at a broker book, with its trigger and gtc."""
    alice = people["alice"]
    pid = _book(settings, alice["id"], name="Live", kind="broker")
    brokers[pid] = WorkingBroker()
    allow_step_up(app)
    body = _body(pid, order_type="stop", trigger_price=210.0, time_in_force="gtc")
    r = client.post("/api/orders/manual", json=body, headers=alice["headers"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["order_type"], out["trigger_price"], out["time_in_force"]) == ("stop", 210, "gtc")
    wrong = client.post(
        "/api/orders/manual", json=_body(pid, order_type="stop"), headers=alice["headers"]
    )
    assert wrong.status_code == 409 and wrong.json()["field"] == "trigger_price"


# ---- the broker's answers on a preview (REQ-EXEC-MAN-11, MAN-12, MAN-19) -----------------


class PreviewBroker(WorkingBroker):
    """A fake broker with a what-if, an account and quotes."""

    def __init__(self, *, wait: threading.Event | None = None, error: Exception | None = None):
        super().__init__()
        self.wait, self.error = wait, error

    def fetch_portfolio(self):
        if self.error is not None:
            raise self.error
        if self.wait is not None:
            self.wait.wait(10)
        return super().fetch_portfolio()

    def fetch_account(self):
        return LiveAccountState(
            equity=50_000.0,
            cash=50_000.0,
            settled_cash=50_000.0,
            available_funds=50_000.0,
            buying_power=50_000.0,
            currency="USD",
            account_type="cash",
        )

    def quotes(self, tickers):
        return {
            t: Quote(ticker=t, last=100.5, bid=100.4, ask=100.6, as_of=NOW, delayed=True)
            for t in tickers
        }

    def what_if(self, order):
        return MarginPreview(
            client_id=order.client_id,
            initial_margin_change=500.0,
            maintenance_margin_change=500.0,
            equity_with_loan_after=49_999.0,
            commission=1.0,
            commission_currency="USD",
        )


def _preview(client, person, pid):
    return client.post(
        "/api/orders/manual/preview",
        json=_body(pid, order_type="limit", limit_price=95.0),
        headers=person["headers"],
    )


def test_a_broker_preview_shows_commission_margin_and_quote(client, people, settings, brokers):
    alice = people["alice"]
    pid = _book(settings, alice["id"], name="Live", kind="broker")
    broker = brokers[pid] = PreviewBroker()
    r = _preview(client, alice, pid)
    assert r.status_code == 200, r.text
    out = r.json()["broker"]
    assert (out["commission"], out["commission_currency"]) == (1.0, "USD")
    assert out["margin"]["initial_margin_change"] == 500.0
    assert out["margin"]["buying_power_used"] == 500.0
    assert out["margin"]["buying_power_after"] == 49_500.0
    quote = out["quote"]
    assert (quote["bid"], quote["ask"], quote["last"]) == (100.4, 100.6, 100.5)
    assert quote["delayed"] is True
    assert r.json()["reference_price"] > 0  # the lake close stands next to it
    assert broker.orders == {}


def test_a_paper_preview_has_no_broker_part(client, people, settings):
    alice = people["alice"]
    pid = _book(settings, alice["id"])
    r = client.post("/api/orders/manual/preview", json=_body(pid), headers=alice["headers"])
    assert r.json()["broker"] is None


@pytest.mark.parametrize("how", ["silent", "unreachable"])
def test_a_broker_that_does_not_answer_says_nothing_was_sent(
    app, client, people, settings, brokers, how
):
    alice = people["alice"]
    pid = _book(settings, alice["id"], name="Live", kind="broker")
    release = threading.Event()
    brokers[pid] = broker = (
        PreviewBroker(wait=release)
        if how == "silent"
        else PreviewBroker(error=BrokerUnavailableError("gateway down on 4002"))
    )
    app.state.services.context.settings.api.upstream_timeout_seconds = 0.3
    try:
        r = _preview(client, alice, pid)
    finally:
        release.set()
    assert r.status_code == 503 and r.json()["code"] == "upstream_unavailable"
    assert "did not answer. Nothing was sent." in r.json()["detail"]
    assert "4002" not in r.text
    assert broker.orders == {}


class DepthBroker(PreviewBroker):
    """A login with market depth: two levels a side, ``age`` seconds old."""

    def __init__(self, age: float) -> None:
        super().__init__()
        self.age = age

    def depth(self, tickers):
        sides = {"bids": ((94.0, 3.0), (93.9, 50.0)), "asks": ((94.2, 3.0), (94.4, 50.0))}
        levels = {s: tuple(BookLevel(p, n) for p, n in rows) for s, rows in sides.items()}
        as_of = datetime.now(UTC) - timedelta(seconds=self.age)
        return {t: OrderBook(t, as_of=as_of, **levels) for t in tickers}


def test_a_preview_prices_the_order_through_the_book(client, people, settings, brokers):
    """REQ-LEAD-TICK-5: 3 at 94.2 and 2 at 94.4, against a middle of 94.1."""
    alice = people["alice"]
    pid = _book(settings, alice["id"], name="Live", kind="broker")
    brokers[pid] = DepthBroker(age=0.0)
    r = _preview(client, alice, pid)
    assert r.status_code == 200, r.text
    depth = r.json()["broker"]["depth"]
    assert (depth["bid"], depth["ask"], depth["levels"]) == (94.0, 94.2, 2)
    assert (depth["quantity"], depth["beyond"], depth["worst_price"]) == (5.0, 0.0, 94.4)
    assert depth["spread"] == pytest.approx(0.2)
    assert depth["average_price"] == pytest.approx(94.28)
    assert depth["cost"] == pytest.approx(0.18 * 5)


def test_an_old_book_leaves_the_normal_cost_line(client, people, settings, brokers):
    alice = people["alice"]
    pid = _book(settings, alice["id"], name="Live", kind="broker")
    brokers[pid] = DepthBroker(age=6.0)
    out = _preview(client, alice, pid).json()["broker"]
    assert out["depth"] is None
    assert out["commission"] == 1.0
