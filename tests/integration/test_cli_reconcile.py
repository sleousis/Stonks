"""CLI tests for ``stonks reconcile`` (roadmap 19.5): list, show and run,
the gateway played by ``FakeIbGateway``."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.cli import app
from stonks.core.clock import FakeClock
from stonks.core.types import Portfolio
from stonks.production.live.checks import run_check
from stonks.store.state import SqliteState
from tests.fakes.ib_gateway import AAPL, T0, FakeIbGateway

CONFIG = """
[lake]
path = "data/lake.duckdb"

[state]
path = "data/state.sqlite"

[registry]
artifacts_dir = "data/artifacts"

[notify]
backends = []

[brokers.ibkr.gateways.paper]
host = "ib-gateway-paper"
port = 4004
mode = "paper"
portfolios = ["pf_default"]
""".strip()


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STONKS_DATA_DIR", raising=False)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(CONFIG)
    (tmp_path / "data").mkdir()
    state = SqliteState(tmp_path / "data" / "state.sqlite")
    state.migrate()
    state.close()
    return tmp_path


def _seed_report(workdir, positions) -> str:
    with SqliteState(workdir / "data" / "state.sqlite") as state:
        broker = SimulatedBroker(portfolio=Portfolio(cash=0.0, positions=positions))
        result = run_check(
            state, broker, "pf_default", "sod", clock=FakeClock(T0), publish=lambda e: None
        )
    return result.report.id


def test_list_and_show(runner, workdir):
    assert "no reconcile reports" in runner.invoke(app, ["reconcile", "list"]).output
    report = _seed_report(workdir, {"MSFT.US": 2.0})
    listed = runner.invoke(app, ["reconcile", "list", "--portfolio", "pf_default"])
    assert listed.exit_code == 0 and report in listed.output and "clean" in listed.output
    shown = runner.invoke(app, ["reconcile", "show", report])
    assert shown.exit_code == 0, shown.output
    assert "sod check" in shown.output and "MSFT.US" in shown.output
    missing = runner.invoke(app, ["reconcile", "show", "rec_nope"])
    assert missing.exit_code == 1


def test_run_checks_a_portfolio_through_its_gateway(runner, workdir, monkeypatch):
    import stonks.execution.brokers.ibkr.factory as factory

    gw = FakeIbGateway()
    gw.set_values(NetLiquidation="1000", TotalCashValue="1000")
    gw.set_position(AAPL, 4)
    monkeypatch.setattr(factory, "default_client_factory", lambda endpoint: gw)

    ok = runner.invoke(app, ["reconcile", "run", "--portfolio", "pf_default"])
    assert ok.exit_code == 0, ok.output
    assert "clean" in ok.output

    gw.connect_failures = 10**6
    gw.connected = False
    down = runner.invoke(app, ["reconcile", "run", "--portfolio", "pf_default", "--kind", "sod"])
    assert down.exit_code == 1 and "outage" in down.output


def test_run_says_when_the_gateway_was_refused(runner, workdir):
    """The gateway names another owner than its portfolio has."""
    path = workdir / "config" / "default.toml"
    path.write_text(CONFIG + '\nowner = "usr_somebody_else"\n')
    out = runner.invoke(app, ["reconcile", "run", "--portfolio", "pf_default"])
    assert out.exit_code == 1, out.output
    assert "fault" in out.output and "did not run" in out.output


def test_run_refuses_an_unlisted_portfolio_and_a_bad_kind(runner, workdir):
    out = runner.invoke(app, ["reconcile", "run", "--portfolio", "pf_other"])
    assert out.exit_code == 1 and "no IB Gateway lists" in out.output
    bad = runner.invoke(app, ["reconcile", "run", "--portfolio", "pf_default", "--kind", "x"])
    assert bad.exit_code == 2


def _lost_stop(workdir) -> None:
    with SqliteState(workdir / "data" / "state.sqlite") as state:
        for cid, side, status, protective in (
            ("e1", "buy", "filled", 0),
            ("e1:stop", "sell", "pending", 1),
        ):
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
                " portfolio_id, protective, created_at, updated_at) VALUES"
                " (?, 'AAPL.US', ?, 10, 'market', ?, ?, 'pf_default', ?, '2026-03-17T14:00:00+00:00',"
                " '2026-03-17T14:00:00+00:00')",
                [cid, side, status, "accepted" if protective else status, protective],
            )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('e1', 'AAPL.US', 10, 200, 0, '2026-03-17T14:00:00+00:00',"
            " 'pf_default')"
        )


def test_settle_stop_books_the_fill_a_person_read_at_the_broker(runner, workdir):
    _lost_stop(workdir)
    base = ["reconcile", "settle-stop", "e1:stop", "--reason", "seen in the app"]
    assert runner.invoke(app, base).exit_code != 0  # neither a price nor --not-filled
    assert runner.invoke(app, [*base, "--price", "180"]).exit_code != 0  # no day
    done = runner.invoke(app, [*base, "--price", "180", "--on", "2026-03-18"])
    assert done.exit_code == 0, done.output
    with SqliteState(workdir / "data" / "state.sqlite") as state:
        [fill] = state.sql("SELECT price, quantity FROM fills WHERE order_client_id = 'e1:stop'")
    assert (fill["price"], fill["quantity"]) == (180, 10)
    again = runner.invoke(app, [*base, "--not-filled"])
    assert again.exit_code == 1 and "already ended" in again.output


def test_settle_stop_marks_a_stop_that_never_filled(runner, workdir):
    _lost_stop(workdir)
    done = runner.invoke(
        app, ["reconcile", "settle-stop", "e1:stop", "--not-filled", "--reason", "expired there"]
    )
    assert done.exit_code == 0, done.output
