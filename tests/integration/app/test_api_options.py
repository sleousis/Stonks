"""Options research over the API (roadmap 17.6): underlyings with stored
chains, a chain with Greeks, the strategies and structures, a payoff, and
an options backtest job with its validation. Synthetic chains (hermetic)."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.options.ingest import ingest_option_quotes
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource
from stonks.store.lake import DuckDBLake
from tests.integration.app.test_api import AUTH, LOOPBACK, _wait_job

FIRST, LAST = date(2026, 1, 2), date(2026, 3, 31)


def seed_option_lake(path) -> None:
    """Synthetic chains for UP.US from its stored closes (the seeded lake)."""
    with DuckDBLake(path) as lake:
        lake.migrate()
        lake.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'UP.US'")
        frame = lake.get_prices("UP.US", FIRST, LAST)
        closes = {d: float(c) for d, c in zip(frame["date"], frame["close"], strict=True)}
        src = SyntheticOptionSource(
            {"UP.US": closes},
            SyntheticChainSpec(horizon_days=70),
            fixed_strikes={"UP.US": [float(k) for k in range(120, 225, 5)]},
        )
        ingest_option_quotes(src, lake, ["UP.US"], since=FIRST, until=LAST)


@pytest.fixture
def client(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    seed_option_lake(settings.lake.path)
    app = create_app(settings, source_factory=lambda: fake_source)
    with TestClient(app, client=LOOPBACK) as c:
        yield c


def test_underlyings_and_a_chain_with_greeks(client):
    assert client.get("/api/options/underlyings").status_code == 401
    listed = client.get("/api/options/underlyings", headers=AUTH).json()["items"]
    assert [u["underlying"] for u in listed] == ["UP.US"]
    up = listed[0]
    assert up["first_day"] == "2026-01-02" and up["last_day"] == "2026-03-31"
    assert up["synthetic"] is True and up["sources"] == ["synthetic"]

    chain = client.get(
        "/api/options/chains/UP.US", params={"as_of": "2026-02-01"}, headers=AUTH
    ).json()
    # a Sunday: the last stored day before it
    assert chain["as_of"] == "2026-01-30"
    assert chain["expiry"] in chain["expiries"] and 0 < chain["days_to_expiry"] <= 60
    assert chain["synthetic"] is True and chain["models"] == ["american_baw"]
    # Prices are in the underlying's currency.
    assert chain["currency"] == "USD"
    strikes = [r["strike"] for r in chain["rows"]]
    assert strikes == sorted(strikes) and len(strikes) == 21
    atm = min(chain["rows"], key=lambda r: abs(r["strike"] - chain["spot"]))
    call, put = atm["call"], atm["put"]
    assert 0.3 < call["delta"] < 0.7 and -0.7 < put["delta"] < -0.3
    assert call["gamma"] > 0 and call["vega"] > 0 and call["theta"] < 0
    assert call["iv"] == pytest.approx(0.25, abs=0.01)
    assert call["bid"] < call["mark"] < call["ask"]

    other = chain["expiries"][-1]
    picked = client.get(
        "/api/options/chains/UP.US", params={"as_of": "2026-01-30", "expiry": other}, headers=AUTH
    ).json()
    assert picked["expiry"] == other and picked["rows"][0]["call"]["contract_id"].endswith(":C:120")
    latest = client.get("/api/options/chains/UP.US", headers=AUTH).json()
    assert latest["as_of"] == "2026-03-31"

    missing = client.get("/api/options/chains/NOPE.US", headers=AUTH)
    assert missing.status_code == 404
    early = client.get("/api/options/chains/UP.US", params={"as_of": "2025-01-01"}, headers=AUTH)
    assert early.status_code == 404
    bad_expiry = client.get(
        "/api/options/chains/UP.US", params={"expiry": "2030-01-18"}, headers=AUTH
    )
    assert bad_expiry.status_code == 404


def test_strategies_structures_and_payoff(client):
    strategies = client.get("/api/options/strategies", headers=AUTH).json()
    ids = {s["id"] for s in strategies}
    assert {"covered_call", "cash_secured_put", "vertical_spread"} <= ids
    csp = next(s for s in strategies if s["id"] == "cash_secured_put")
    assert csp["hypothesis"] and csp["structures"] and csp["parameters"]

    structures = {s["name"]: s for s in client.get("/api/options/structures", headers=AUTH).json()}
    assert "close_group" not in structures and structures["covered_call"]["holds_shares"]

    body = {"underlying": "UP.US", "as_of": "2026-02-02", "structure": "bull_call_spread"}
    payoff = client.post("/api/options/payoff", json=body, headers=AUTH)
    assert payoff.status_code == 200, payoff.text
    p = payoff.json()
    assert p["as_of"] == "2026-02-02" and len(p["legs"]) == 2
    assert [leg["quantity"] for leg in p["legs"]] == [1, -1]
    assert p["cost"] > 0 and p["max_loss"] == pytest.approx(p["cost"])
    assert len(p["breakevens"]) == 1 and len(p["points"]) > 50

    naked = client.post(
        "/api/options/payoff", json=body | {"structure": "long_call", "delta": 0.4}, headers=AUTH
    ).json()
    assert naked["max_gain"] is None and naked["max_loss"] > 0

    unknown = client.post(
        "/api/options/payoff", json=body | {"structure": "close_group"}, headers=AUTH
    )
    assert unknown.status_code == 422
    bad_delta = client.post("/api/options/payoff", json=body | {"delta": 1.5}, headers=AUTH)
    assert bad_delta.status_code == 422


def test_backtest_job_with_validation(client):
    body = {
        "strategy": "cash_secured_put",
        "underlyings": ["UP.US"],
        "start": "2026-01-02",
        "end": "2026-03-31",
    }
    assert client.post("/api/options/backtests", json=body).status_code == 401
    resp = client.post("/api/options/backtests", json=body, headers=AUTH)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["kind"] == "options_backtest"
    assert _wait_job(client, job["id"])["status"] == "succeeded"
    result = client.get(f"/api/options/backtests/{job['id']}/result", headers=AUTH)
    assert result.status_code == 200, result.text
    r = result.json()
    assert r["strategy"] == "cash_secured_put" and r["days"] == len(r["equity"]) > 50
    assert r["fills"] > 0 and r["synthetic"] is True
    assert {v["test_id"] for v in r["validation"]} == {
        "oos",
        "deflated_sharpe",
        "fill_stress",
        "missing_quotes",
        "cost_stress",
    }
    assert r["verdict"] in ("passed", "failed")
    assert r["verdict"] == ("passed" if all(v["passed"] for v in r["validation"]) else "failed")
    # generated chains only: never evidence, whatever the checks say (REQ-ADV-OPTDATA-12)
    assert r["real_quote_days"] == 0 and r["min_real_quote_days"] == 60
    assert r["evidence"] is False and r["evidence_note"].startswith("Not evidence yet: UP.US")


def test_backtest_requests_are_checked_before_queueing(client):
    body = {
        "strategy": "vertical_spread",
        "underlyings": ["UP.US"],
        "start": "2026-01-02",
        "end": "2026-02-27",
        "validation": False,
    }
    unknown = client.post("/api/options/backtests", json=body | {"strategy": "nope"}, headers=AUTH)
    assert unknown.status_code == 422
    bad_param = client.post(
        "/api/options/backtests", json=body | {"params": {"lookback": 5000}}, headers=AUTH
    )
    assert bad_param.status_code == 422
    no_chains = client.post(
        "/api/options/backtests", json=body | {"underlyings": ["FLAT.US"]}, headers=AUTH
    )
    assert no_chains.status_code == 422 and "stonks options ingest" in no_chains.text
    inverted = client.post(
        "/api/options/backtests", json=body | {"start": "2026-03-01"}, headers=AUTH
    )
    assert inverted.status_code == 422

    job = client.post("/api/options/backtests", json=body, headers=AUTH).json()
    assert _wait_job(client, job["id"])["status"] == "succeeded"
    r = client.get(f"/api/options/backtests/{job['id']}/result", headers=AUTH).json()
    assert r["verdict"] == "not_run" and r["validation"] == []


def _hold(settings, positions: dict[str, float]) -> None:
    import json

    from stonks.store.state import SqliteState

    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
            " portfolio_id, source) VALUES ('2026-03-31T21:00:00+00:00', '2026-03-31', 1000, ?,"
            " 0, 'pf_default', 'tick')",
            [json.dumps(positions)],
        )


def test_payoff_has_a_stress_grid(client):
    # REQ-ADV-OPTRISK-6: spot moves of 5, 10 and 20 percent each way and
    # vol shifts of 10 points each way.
    body = {"underlying": "UP.US", "as_of": "2026-02-02", "structure": "long_call", "delta": 0.4}
    p = client.post("/api/options/payoff", json=body, headers=AUTH).json()
    grid = p["stress"]
    assert grid["vol_shifts"] == [-0.1, 0.0, 0.1]
    assert [r["spot_move"] for r in grid["rows"]] == [-0.2, -0.1, -0.05, 0.0, 0.05, 0.1, 0.2]
    flat = next(r for r in grid["rows"] if r["spot_move"] == 0.0)
    assert flat["profits"][1] == pytest.approx(0.0, abs=1e-6)
    up = grid["rows"][-1]["profits"][1]
    down = grid["rows"][0]["profits"][1]
    assert up > 0 > down
    assert grid["worst"] == pytest.approx(min(min(r["profits"]) for r in grid["rows"]))


def test_covered_call_yield_on_holdings(client, settings):
    # REQ-ADV-OPTVIEW-8
    _hold(settings, {"UP.US": 250.0, "DN.US": 50.0})
    assert client.get("/api/options/covered-calls").status_code == 401
    got = client.get("/api/options/covered-calls", params={"delta": 0.3, "dte": 30}, headers=AUTH)
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["portfolio_id"] == "pf_default" and view["delta"] == 0.3
    rows = {r["underlying"]: r for r in view["rows"]}
    up = rows["UP.US"]
    assert up["status"] == "ok" and up["contracts"] == 2
    assert up["as_of"] == "2026-03-31" and up["premium"] > 0
    assert up["premium_yield"] == pytest.approx(up["premium"] / up["spot"])
    assert view["income"] == pytest.approx(up["income"])
    assert rows["DN.US"]["status"] == "no_chain"
    bad = client.get("/api/options/covered-calls", params={"dte": 3}, headers=AUTH)
    assert bad.status_code == 422
    other = client.get(
        "/api/options/covered-calls", params={"portfolio_id": "pf_nope"}, headers=AUTH
    )
    assert other.status_code == 404


def test_underlyings_report_storage(client):
    # REQ-ADV-OPTDATA-16
    [up] = client.get("/api/options/underlyings", headers=AUTH).json()["items"]
    assert up["rows"] > 0 and up["bytes"] > up["rows"] * 100


def test_payoff_draws_the_value_today_and_at_a_chosen_date(client):
    """REQ-ADV-OPTVIEW-5: the value before expiry from the pricing model."""
    body = {"underlying": "UP.US", "as_of": "2026-02-02", "structure": "long_call", "delta": 0.5}
    plain = client.post("/api/options/payoff", json=body, headers=AUTH).json()
    assert plain["priced_on"] is None and plain["dated"] is None
    today = {p["spot"]: p["profit"] for p in plain["today"]}
    expiry = {p["spot"]: p["profit"] for p in plain["points"]}
    assert set(today) == set(expiry)
    # A long call is worth at least its expiry value before expiry.
    assert all(today[s] >= expiry[s] - 1e-6 for s in today)

    leg_expiry = plain["legs"][0]["expiry"]
    dated = client.post(
        "/api/options/payoff", json=body | {"priced_on": "2026-02-20"}, headers=AUTH
    ).json()
    assert dated["priced_on"] == "2026-02-20" and len(dated["dated"]) == len(dated["points"])
    on = {p["spot"]: p["profit"] for p in dated["dated"]}
    assert all(expiry[s] - 1e-6 <= on[s] <= today[s] + 1e-6 for s in on)

    for bad in ("2026-02-02", "2030-01-01"):
        late = client.post("/api/options/payoff", json=body | {"priced_on": bad}, headers=AUTH)
        assert late.status_code == 422, late.text
        assert leg_expiry in late.json()["detail"]


def test_volatility_term_structure_skew_and_expected_move(client):
    """REQ-ADV-OPTVIEW-6."""
    assert client.get("/api/options/volatility/UP.US").status_code == 401
    view = client.get(
        "/api/options/volatility/UP.US", params={"as_of": "2026-01-30"}, headers=AUTH
    ).json()
    assert view["as_of"] == "2026-01-30" and view["synthetic"] is True
    assert view["currency"] == "USD"
    term = view["term"]
    assert len(term) >= 2 and [p["days"] for p in term] == sorted(p["days"] for p in term)
    for p in term:
        assert p["atm_iv"] == pytest.approx(0.25, abs=0.02)
        assert p["expected_move"] == pytest.approx(p["straddle"]) and p["expected_move"] > 0
    assert view["skew_expiry"] and view["skew"]
    assert {p["right"] for p in view["skew"]} == {"call", "put"}

    other = term[-1]["expiry"]
    picked = client.get(
        "/api/options/volatility/UP.US",
        params={"as_of": "2026-01-30", "expiry": other},
        headers=AUTH,
    ).json()
    assert picked["skew_expiry"] == other
    assert client.get("/api/options/volatility/NOPE.US", headers=AUTH).status_code == 404
    bad = client.get("/api/options/volatility/UP.US", params={"expiry": "2030-01-18"}, headers=AUTH)
    assert bad.status_code == 404


def test_a_chain_says_how_old_it_is_and_how_it_was_priced(client):
    """REQ-ADV-OPTDATA-14 and REQ-ADV-OPTPRICE-11: the seeded chain is many
    trading days old, and the lake has no Treasury yields."""
    chain = client.get(
        "/api/options/chains/UP.US", params={"as_of": "2026-01-30"}, headers=AUTH
    ).json()
    assert chain["as_of"] == "2026-01-30"
    assert chain["stale"] is True and chain["trading_days_old"] > 3
    assert chain["pricing_note"].startswith("Priced at a flat 0.00% interest rate")
    payoff = client.post(
        "/api/options/payoff",
        json={"underlying": "UP.US", "as_of": "2026-01-30", "structure": "bull_call_spread"},
        headers=AUTH,
    ).json()
    assert payoff["stale"] is True and payoff["pricing_note"] == chain["pricing_note"]
    vols = client.get(
        "/api/options/volatility/UP.US", params={"as_of": "2026-01-30"}, headers=AUTH
    ).json()
    assert vols["pricing_note"] == chain["pricing_note"]


def test_every_options_view_prices_on_the_same_treasury_yields(client):
    """The chain, the volatility table and the payoff's value today solve
    one option's vol with one rate, so they never disagree on a page."""
    import stonks.app.options as module
    from stonks.options.market import PricingMarket

    seen: list[PricingMarket | None] = []
    options = client.app.state.services.options

    def spy(name):
        real = getattr(module, name)

        def call(*args, **kwargs):
            seen.append(kwargs.get("market"))
            return real(*args, **kwargs)

        return call

    with pytest.MonkeyPatch.context() as patch:
        for name in ("dated_payoff", "term_structure", "expiry_skew"):
            patch.setattr(module, name, spy(name))
        options.volatility("UP.US", as_of=date(2026, 1, 30))
        options.payoff(
            module.OptionPayoffRequest(
                underlying="UP.US",
                as_of=date(2026, 1, 30),
                structure="long_call",
                priced_on=date(2026, 2, 5),
            )
        )
    assert len(seen) == 4 and all(isinstance(m, PricingMarket) for m in seen)


def test_volatility_shows_iv_rank_and_percentile_over_a_stated_lookback(client):
    """REQ-ADV-OPTVIEW-7: from the stored daily at-the-money IV history
    (REQ-ADV-OPTDATA-10), point in time, over the lookback the view names."""
    view = client.get(
        "/api/options/volatility/UP.US", params={"as_of": "2026-03-31"}, headers=AUTH
    ).json()
    rank = view["iv_rank"]
    assert rank["bucket_days"] == 30 and rank["lookback_days"] == 365
    assert rank["as_of"] == "2026-03-31" and rank["days"] >= rank["min_days"] == 20
    assert 0 <= rank["rank"] <= 100 and 0 <= rank["percentile"] <= 100
    assert rank["low"] <= rank["iv"] <= rank["high"]

    # Never a day after the chain: an early chain has too little history.
    early = client.get(
        "/api/options/volatility/UP.US", params={"as_of": "2026-01-09"}, headers=AUTH
    ).json()["iv_rank"]
    assert early["as_of"] <= "2026-01-09" and early["days"] < 20
    assert early["rank"] is None and early["percentile"] is None

    short = client.get(
        "/api/options/volatility/UP.US",
        params={"as_of": "2026-03-31", "lookback_days": 30},
        headers=AUTH,
    ).json()["iv_rank"]
    assert short["lookback_days"] == 30 and short["days"] < rank["days"]
    bad = client.get("/api/options/volatility/UP.US", params={"lookback_days": 5}, headers=AUTH)
    assert bad.status_code == 422
