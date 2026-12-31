"""Which broker a portfolio trades at: the one rule the jobs, the kill
switch, manual orders and the live pages share
(``production/portfolio_broker.py``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.app.manual_orders import BrokerClosedError, api_broker
from stonks.config import Settings
from stonks.production import portfolio_broker as pb
from stonks.store.state import SqliteState


class LedgerBroker:
    """Reads the state store on every call, as the real adapters do."""

    def __init__(self, state: SqliteState) -> None:
        self.state = state
        self.closed = 0

    def orders(self) -> int:
        return self.state.sql("SELECT COUNT(*) FROM orders")[0][0]

    def close(self) -> None:
        self.orders()  # an adapter may still write on its way out
        self.closed += 1


@pytest.fixture
def settings(tmp_path) -> Settings:
    settings = Settings()
    settings.state.path = tmp_path / "state.sqlite"
    return settings


@pytest.fixture
def state(settings):
    with SqliteState(settings.state.path) as state:
        state.migrate()
        yield state


@pytest.fixture
def linked(state) -> str:
    """A portfolio of kind ``broker``, linked to a connection."""
    trader = Scope.for_user(UserRepository(state).create(display_name="T", role=Role.TRADER,
                                                         actor="t"))  # fmt: skip
    pid = PortfolioRepository(state).create(trader, name="T book").id
    _link(state, pid, trader.user_id, "fake_trading")
    return pid


def _link(state: SqliteState, pid: str, user_id: str | None, provider: str) -> None:
    state.execute(
        "INSERT INTO broker_connections (id, user_id, provider, status, created_at, updated_at)"
        " VALUES (?, ?, ?, 'active', 'x', 'x')",
        [f"con_{provider}", user_id, provider],
    )
    state.execute(
        "UPDATE portfolios SET kind = 'broker', broker_connection_id = ?,"
        " external_account_id = 'acc' WHERE id = ?",
        [f"con_{provider}", pid],
    )


def _external(settings: Settings, kind: str = "ibkr") -> Settings:
    settings.brokers.kind = kind  # type: ignore[assignment]
    return settings


def test_simulated_money_has_no_broker(settings, state):
    assert pb.trades_at_broker(state, settings, "pf_default") is False
    assert pb.open_portfolio_broker(settings, state, "pf_default") is None


def test_an_unknown_portfolio_is_refused_and_not_taken_for_one_without_a_broker(settings, state):
    with pytest.raises(ValueError, match="'pf_nope' not found"):
        pb.open_portfolio_broker(settings, state, "pf_nope")


@pytest.mark.parametrize("session", ["tick", "api"])
def test_the_default_portfolio_opens_the_broker_of_the_settings(
    settings, state, session, monkeypatch
):
    seen: dict = {}
    monkeypatch.setattr(
        "stonks.execution.brokers.make_broker",
        lambda settings, _pf, **kw: seen.update(settings=settings, **kw) or "gateway",
    )
    _external(settings)
    assert pb.trades_at_broker(state, settings, "pf_default")
    assert pb.open_portfolio_broker(settings, state, "pf_default", session=session) == "gateway"
    assert seen["ibkr_role"] == session
    kept = settings.brokers.ibkr.reconnect_deadline_seconds
    assert seen["settings"].brokers.ibkr.reconnect_deadline_seconds == kept > 0
    # a caller a person waits on tries a dead gateway once
    pb.open_portfolio_broker(settings, state, "pf_default", session=session, one_try=True)
    assert seen["settings"].brokers.ibkr.reconnect_deadline_seconds == 0.0
    assert settings.brokers.ibkr.reconnect_deadline_seconds == kept


@pytest.mark.parametrize("kind", ["simulated", "ibkr"])
def test_a_linked_portfolio_opens_its_connection(settings, state, linked, kind, monkeypatch):
    """Whatever ``[brokers]`` says: that is the default portfolio's broker."""
    seen: list = []
    monkeypatch.setattr(
        pb, "linked_trader", lambda _s, account, **kw: seen.append((account.id, kw)) or "trader"
    )
    _external(settings, kind)
    assert pb.trades_at_broker(state, settings, linked)
    opened = pb.open_portfolio_broker(settings, state, linked, session="api", one_try=True)
    assert opened == "trader"
    lake = settings.lake.path  # where an IBKR trader finds a stored FX rate
    assert seen == [(linked, {"session": "api", "one_try": True, "lake_path": lake})]
    assert pb.open_portfolio_broker(settings, state, linked, trader=lambda a: a.id) == linked


def test_imported_statements_have_no_broker(settings, state, linked):
    owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [linked])[0][0]
    _link(state, linked, owner, "csv")
    assert pb.imported_only(state, linked)
    assert pb.trades_at_broker(state, settings, linked) is False
    assert pb.open_portfolio_broker(settings, state, linked) is None


@pytest.mark.parametrize(("one_try", "deadline"), [(True, 0.0), (False, 120.0)])
def test_a_linked_gateway_is_tried_as_long_as_the_caller_can_wait(
    settings, state, linked, one_try, deadline, monkeypatch
):
    seen: list = []

    class Service:
        def __init__(self, _state, config) -> None:
            self.config = config

        def open_trader(self, scope, portfolio_id, *, session, lake_path):
            assert lake_path == settings.lake.path
            seen.append((self.config.ibkr.reconnect_deadline_seconds, scope.actor, session))

    monkeypatch.setattr("stonks.connections.service.ConnectionService", Service)
    pb.open_portfolio_broker(settings, state, linked, session="api", one_try=one_try)
    pb.open_portfolio_broker(settings, state, linked, one_try=one_try)
    assert seen == [(deadline, "service:api", "api"), (deadline, "service:scheduler", "tick")]


def test_the_state_stays_open_as_long_as_the_broker(settings, state, linked, monkeypatch):
    monkeypatch.setattr(pb, "linked_trader", lambda s, _account, **_: LedgerBroker(s))
    broker = pb.open_api_broker(settings, linked)
    assert isinstance(broker, LedgerBroker)  # still the adapter, not a wrapper
    assert broker.orders() == 0
    broker.close()
    assert broker.closed == 1
    with pytest.raises(RuntimeError, match="closed"):
        broker.orders()


def test_a_broker_that_cannot_be_opened_raises_and_leaves_no_state_open(
    settings, state, linked, monkeypatch
):
    used: list[SqliteState] = []

    def refused(s, _account, **_):
        used.append(s)
        raise ConnectionError("no route")

    monkeypatch.setattr(pb, "linked_trader", refused)
    with pytest.raises(ConnectionError, match="no route"):
        pb.open_api_broker(settings, linked)
    with pytest.raises(RuntimeError, match="closed"):
        used[0].sql("SELECT 1")
    assert pb.open_api_broker(settings, "pf_default") is None


def test_a_closed_broker_says_why_in_words_a_person_can_use(settings, state, linked):
    """U-15: Going live showed the portfolio's id and one sentence in another."""
    state.execute("UPDATE portfolios SET broker_connection_id = NULL WHERE id = ?", [linked])
    account = SimpleNamespace(id=linked, kind="broker")
    with pytest.raises(BrokerClosedError) as raised:
        api_broker(SimpleNamespace(settings=settings), account)  # type: ignore[arg-type]
    assert raised.value.reason == "this portfolio is not linked to a broker account"
    assert str(raised.value).startswith("Stonks cannot trade at this portfolio's broker: ")
    assert linked not in str(raised.value)
