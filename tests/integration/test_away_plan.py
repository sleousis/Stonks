"""REQ-OPS-ABS-7: before a planned absence the owner lists what will need
them in those dates: the weekly broker login, waiting tickets, the data
plan's end date and reviews that fall due."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.production.away import away_plan


@pytest.fixture
def settings(tmp_path):
    from stonks.config import Settings

    return Settings(state={"path": tmp_path / "state.sqlite"}, notify={"backends": []})


def _with_gateway(settings):
    from stonks.execution.brokers.ibkr.settings import IbkrGatewayConfig

    gateway = IbkrGatewayConfig(host="127.0.0.1", port=4002, mode="paper")
    ibkr = settings.brokers.ibkr.model_copy(update={"gateways": {"main": gateway}})
    brokers = settings.brokers.model_copy(update={"ibkr": ibkr})
    return settings.model_copy(update={"brokers": brokers})


def test_nothing_due_is_an_empty_list(state, settings):
    assert away_plan(state, settings, date(2027, 2, 1), date(2027, 2, 7)) == []


def test_each_sunday_needs_the_broker_login_while_a_gateway_is_set(state, settings):
    items = away_plan(state, _with_gateway(settings), date(2027, 2, 1), date(2027, 2, 14))
    logins = [i for i in items if i.kind == "broker_login"]
    assert [i.on for i in logins] == [date(2027, 2, 7), date(2027, 2, 14)]
    assert "main" in logins[0].detail


def test_the_data_plan_end_inside_the_dates_is_listed(state, settings):
    ensure = settings.ensure.model_copy(update={"plan_ends": {"eodhd": date(2027, 2, 10)}})
    s = settings.model_copy(update={"ensure": ensure})
    [item] = away_plan(state, s, date(2027, 2, 1), date(2027, 2, 14))
    assert item.kind == "data_plan" and item.on == date(2027, 2, 10)
    assert away_plan(state, s, date(2027, 3, 1), date(2027, 3, 14)) == []


def test_a_plan_with_no_end_recorded_is_left_out(state, settings):
    ensure = settings.ensure.model_copy(update={"plan_ends": {"eodhd": None}})
    s = settings.model_copy(update={"ensure": ensure})
    assert away_plan(state, s, date(2027, 2, 1), date(2027, 2, 7)) == []


def test_waiting_tickets_are_listed_with_their_deadline(state, settings):
    state.execute(
        "INSERT INTO order_tickets (id, portfolio_id, as_of, client_id, ticker, side,"
        " quantity, order_json, status, submit_after, expires_at, created_at, updated_at)"
        " VALUES ('tkt_1', 'pf_default', '2027-02-01', 'tkt-c1', 'AAPL.US', 'buy', 5, '{}',"
        " 'awaiting_approval', '2027-02-02T14:00:00+00:00', '2027-02-02T20:00:00+00:00',"
        " '2027-02-01T21:00:00+00:00', '2027-02-01T21:00:00+00:00')"
    )
    [item] = away_plan(state, settings, date(2027, 2, 1), date(2027, 2, 7))
    assert item.kind == "ticket" and item.on == date(2027, 2, 2)
    assert "AAPL.US" in item.detail and item.link == "/orders/approvals"


def test_the_quarter_end_review_is_listed_until_signed_off(state, settings):
    items = away_plan(state, settings, date(2027, 3, 25), date(2027, 4, 5))
    [review] = [i for i in items if i.kind == "controls_review"]
    assert review.on == date(2027, 3, 31) and "2027-Q1" in review.title
    state.execute(
        "INSERT INTO controls_reviews (quarter, signed_off_by, signed_off_at)"
        " VALUES ('2027-Q1', 'user:a', 'x')"
    )
    items = away_plan(state, settings, date(2027, 3, 25), date(2027, 4, 5))
    assert [i for i in items if i.kind == "controls_review"] == []


def test_the_list_is_sorted_by_day(state, settings):
    ensure = settings.ensure.model_copy(update={"plan_ends": {"eodhd": date(2027, 2, 3)}})
    s = _with_gateway(settings.model_copy(update={"ensure": ensure}))
    items = away_plan(state, s, date(2027, 2, 1), date(2027, 2, 14))
    assert [i.on for i in items] == sorted(i.on for i in items)


def test_the_end_may_not_come_before_the_start(state, settings):
    with pytest.raises(ValueError):
        away_plan(state, settings, date(2027, 2, 7), date(2027, 2, 1))


def test_the_cli_lists_the_dates(tmp_path, monkeypatch):
    """``stonks ops away --from --to`` prints one line per item, or says
    nothing needs the owner."""
    from typer.testing import CliRunner

    from stonks.cli import app
    from stonks.store.state import SqliteState

    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    from stonks.config import load_settings

    with SqliteState(load_settings(None).state.path) as s:
        s.migrate()
    runner = CliRunner()
    quiet = runner.invoke(app, ["ops", "away", "--from", "2027-02-01", "--to", "2027-02-07"])
    assert quiet.exit_code == 0, quiet.output
    assert "nothing needs you" in quiet.output
    review = runner.invoke(
        app, ["ops", "away", "--from", "2027-03-25", "--to", "2027-04-02", "--json"]
    )
    assert review.exit_code == 0, review.output
    assert '"controls_review"' in review.output
    bad = runner.invoke(app, ["ops", "away", "--from", "2027-04-02", "--to", "2027-03-25"])
    assert bad.exit_code == 2
