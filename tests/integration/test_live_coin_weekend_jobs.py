"""Coins trade on every day, so the checks that guard a real-money
portfolio holding them run on weekends and holidays too (REQ-LEAD-COIN-4),
and live coin tickets go out in their own window on all seven days
(REQ-LEAD-COIN-2)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.config import HealthConfig
from stonks.production.live.coins import live_coin_holdings
from stonks.scheduling.config import default_jobs
from stonks.scheduling.jobs import build_trigger

PF = "pf_default"
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)  # a Saturday, and Boxing Day
SATURDAY = date(2026, 12, 26)
CHRISTMAS = date(2026, 12, 25)


def _stage(state, stage: str) -> None:
    state.execute(
        "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction, actor,"
        " reason, gate_report_json, created_at) VALUES (?, 'sim_paper', ?, 'promote', 'u',"
        " 'test', '{}', ?)",
        [PF, stage, NOW.isoformat()],
    )
    state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [stage, PF])


def _bought(state, ticker: str, qty: float = 1.0, *, side: str = "buy", n: int = 0) -> None:
    cid = f"c{n}:{ticker}:{side}"
    at = (NOW - timedelta(days=2)).isoformat()
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " portfolio_id, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, 'market', 'filled', 'filled', ?, ?, ?)",
        [cid, ticker, side, qty, PF, at, at],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, ?, ?, 100, 0, ?, ?)",
        [cid, ticker, qty, at, PF],
    )


class _Paper:
    """Settings whose system broker is a paper account."""

    class brokers:
        kind = "simulated"


@pytest.fixture
def live_coins(state):
    _stage(state, "live_small")
    _bought(state, "BTC-USD.CC", 0.5)
    _bought(state, "AAPL.US", 10)
    return state


def test_a_real_money_portfolio_with_coins_is_found(live_coins):
    assert live_coin_holdings(live_coins, _Paper(), now=NOW) == {PF: ["BTC-USD.CC"]}


def test_the_asset_class_names_a_coin_without_the_suffix(live_coins):
    _bought(live_coins, "SOL-EUR", 2, n=1)
    found = live_coin_holdings(live_coins, _Paper(), now=NOW, asset_classes={"SOL-EUR": "crypto"})
    assert found == {PF: ["BTC-USD.CC", "SOL-EUR"]}


def test_coins_sold_in_full_or_on_paper_do_not_count(state):
    _bought(state, "BTC-USD.CC", 0.5)
    assert live_coin_holdings(state, _Paper(), now=NOW) == {}  # paper portfolio
    _stage(state, "live_small")
    _bought(state, "BTC-USD.CC", 0.5, side="sell", n=1)
    assert live_coin_holdings(state, _Paper(), now=NOW) == {}


def _fires_on(job_name: str, day: date) -> bool:
    [job] = [j for j in default_jobs() if j.name == job_name]
    trigger = build_trigger(job.trigger)
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return bool(trigger.fires_between(start - timedelta(seconds=1), start + timedelta(days=1)))


@pytest.mark.parametrize(
    "job",
    [
        "crypto_live_submit",
        "crypto_live_submit_recheck",
        "crypto_live_submit_last_check",
        "crypto_reconcile",
        "health",
        "stop_watch",
    ],
)
@pytest.mark.parametrize("day", [SATURDAY, CHRISTMAS])
def test_the_coin_checks_run_on_weekends_and_holidays(job, day):
    assert _fires_on(job, day)


def test_the_coin_submit_jobs_fire_inside_the_coin_window():
    from stonks.production.live.settings import SubmitSettings
    from stonks.production.tickets import crypto_submit_window

    window = crypto_submit_window(
        datetime(2026, 12, 25, 22, 0, tzinfo=UTC), SubmitSettings().crypto
    )
    for name in (
        "crypto_live_submit",
        "crypto_live_submit_recheck",
        "crypto_live_submit_last_check",
    ):
        [job] = [j for j in default_jobs() if j.name == name]
        assert job.action == "live_submit" and job.catch_up == "none"
        fire = build_trigger(job.trigger).next_fire(datetime(2026, 12, 25, 22, 0, tzinfo=UTC))
        assert fire is not None
        assert window.submit_after <= fire.scheduled_for < window.expires_at


def test_the_coin_reconcile_checks_only_portfolios_holding_live_coins():
    [job] = [j for j in default_jobs() if j.name == "crypto_reconcile"]
    assert job.action == "live_reconcile"
    assert job.params == {"kind": "adhoc", "only_live_coins": True}


def test_a_stale_live_coin_price_fails_health_on_a_saturday(live_coins, tmp_path):
    from stonks.production.health import coin_freshness

    latest = {"BTC-USD.CC": date(2026, 12, 23)}
    [check] = coin_freshness(latest, ["BTC-USD.CC"], HealthConfig(), NOW)
    assert check.name == "coin_freshness:BTC-USD.CC" and not check.ok
    assert "3d old" in check.detail
    fresh = {"BTC-USD.CC": date(2026, 12, 25)}
    [check] = coin_freshness(fresh, ["BTC-USD.CC"], HealthConfig(), NOW)
    assert check.ok
    [missing] = coin_freshness({}, ["BTC-USD.CC"], HealthConfig(), NOW)
    assert not missing.ok


def test_a_stale_coin_alerts_but_does_not_halt_every_book():
    from stonks.production.halts import OPERATIONAL_CHECKS

    assert "coin_freshness" not in OPERATIONAL_CHECKS
