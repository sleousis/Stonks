"""Factor routes over the API: the catalog, one factor, formula checks,
values at a date, and a tear sheet job with its typed result."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from tests.integration.app.test_api import AUTH, LOOPBACK, _wait_job
from tests.integration.app.test_factors_service import TICKERS, seed_factor_lake


@pytest.fixture
def client(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    seed_factor_lake(settings.lake.path)
    app = create_app(settings, source_factory=lambda: fake_source)
    with TestClient(app, client=LOOPBACK) as c:
        yield c


def test_catalog_and_one_factor(client):
    body = client.get("/api/factors", params={"set": "classic"}).json()
    assert {f["id"] for f in body["factors"]} >= {"mom_12_1", "low_vol_60"}
    assert any(s["name"] == "alpha158" and s["count"] == 157 for s in body["sets"])
    assert client.get("/api/factors", params={"set": "nope"}).status_code == 404
    one = client.get("/api/factors/KMID").json()
    assert one["expression"] == "Div(Sub($close,$open),$open)"
    assert client.get("/api/factors/nope").status_code == 404


def test_check_and_values(client):
    ok = client.post(
        "/api/factors/check", json={"expression": "Mean($close,5)/$close"}, headers=AUTH
    )
    assert ok.status_code == 200 and ok.json()["ok"] is True
    bad = client.post("/api/factors/check", json={"expression": "Ref($close,-1)"}, headers=AUTH)
    assert bad.json()["ok"] is False
    values = client.post(
        "/api/factors/values",
        json={"factor": "ROC20", "universe": TICKERS, "as_of": "2026-03-02"},
        headers=AUTH,
    )
    assert values.status_code == 200, values.text
    assert len(values.json()["values"]) == len(TICKERS)
    both = client.post(
        "/api/factors/values",
        json={"factor": "ROC20", "universe": TICKERS, "universe_id": "fac", "as_of": "2026-03-02"},
        headers=AUTH,
    )
    assert both.status_code == 422
    formula = client.post(
        "/api/factors/values",
        json={"factor": "$close > 3", "universe": TICKERS, "as_of": "2026-03-02"},
        headers=AUTH,
    )
    assert formula.status_code == 422


def test_tearsheet_job_and_typed_result(client):
    body = {
        "factor": "mom_6_1",
        "universe": TICKERS,
        "start": "2025-09-01",
        "end": "2026-03-31",
        "horizons": [1, 5],
    }
    assert client.post("/api/factors/tearsheets", json=body).status_code == 401
    resp = client.post("/api/factors/tearsheets", json=body, headers=AUTH)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["kind"] == "factor_tearsheet"
    assert job["cancellable"] or job["status"] == "succeeded"
    assert _wait_job(client, job["id"])["status"] == "succeeded"
    result = client.get(f"/api/factors/tearsheets/{job['id']}/result")
    assert result.status_code == 200, result.text
    sheet = result.json()
    assert sheet["status"] == "ok"
    assert sheet["factor"]["id"] == "mom_6_1"
    assert [h["horizon"] for h in sheet["horizons"]] == [1, 5]
    assert set(sheet["ic_by_group"]) == {"sector", "asset_class", "size"}
    bad = client.post(
        "/api/factors/tearsheets", json=body | {"factor": "Ref($close,-2)"}, headers=AUTH
    )
    assert bad.status_code == 422
    inverted = client.post(
        "/api/factors/tearsheets", json=body | {"start": "2026-04-01"}, headers=AUTH
    )
    assert inverted.status_code == 422


def test_a_tear_sheet_counts_as_a_trial(client, settings):
    """REQ-UNIV-FAC-12: a tear sheet run from the API is a trial in the
    factor bench's family, linked to its job (and so to who ran it)."""
    from stonks.factors.bench import BENCH_FAMILY
    from stonks.store.state import SqliteState

    body = {"factor": "mom_6_1", "universe": TICKERS, "start": "2025-09-01", "end": "2026-03-31"}
    resp = client.post("/api/factors/tearsheets", json=body, headers=AUTH)
    job_id = resp.json()["id"]
    assert _wait_job(client, job_id)["status"] == "succeeded"
    with SqliteState(settings.state.path) as state:
        runs = state.sql("SELECT * FROM lab_runs WHERE job_id = ?", [job_id])
        assert len(runs) == 1
        run = runs[0]
        assert run["family"] == BENCH_FAMILY
        assert run["tuner"] == "factor_tearsheet"
        assert run["verdict"] == "pass"
        trials = state.sql("SELECT * FROM lab_trials WHERE run_id = ?", [run["id"]])
    assert len(trials) == 1
    assert '"mom_6_1"' in trials[0]["params_json"]


def test_values_too_big_for_a_request_run_as_a_job(client, settings):
    """REQ-UNIV-FAC-15, REQ-UNIV-XC-2: refused up front with a reason, then
    the same request as a job gives the same view."""
    body = {"factor": "ROC20", "universe": TICKERS, "as_of": "2026-03-02"}
    direct = client.post("/api/factors/values", json=body, headers=AUTH).json()
    settings.factors.values_job_tickers = len(TICKERS) - 1
    res = client.post("/api/factors/values", json=body, headers=AUTH)
    assert res.status_code == 409, res.text
    assert res.json()["code"] == "needs_job"
    assert "too many for one request" in res.json()["detail"]
    queued = client.post("/api/factors/values/jobs", json=body, headers=AUTH)
    assert queued.status_code == 202, queued.text
    assert queued.json()["kind"] == "factor_values" and queued.json()["cancellable"]
    assert _wait_job(client, queued.json()["id"])["status"] == "succeeded"
    result = client.get(f"/api/factors/values/jobs/{queued.json()['id']}/result", headers=AUTH)
    assert result.status_code == 200, result.text
    assert result.json() == direct


def test_slow_values_are_cut_off(client, settings):
    settings.factors.request_seconds = 0.000001
    body = {"factor": "ROC20", "universe": TICKERS, "as_of": "2026-03-02"}
    res = client.post("/api/factors/values", json=body, headers=AUTH)
    assert res.status_code == 409 and res.json()["code"] == "needs_job"


def test_values_over_the_cap_of_names_are_refused(client, monkeypatch):
    """A stored universe counts too, not only a typed list."""
    from stonks.app import factors as module

    monkeypatch.setattr(module, "MAX_UNIVERSE", 5)
    body = {"factor": "ROC20", "universe_id": "fac", "as_of": "2026-03-02"}
    res = client.post("/api/factors/values", json=body, headers=AUTH)
    assert res.status_code == 422 and "cap of 5" in res.json()["detail"]


def test_value_sources_name_the_source_of_each_statement_value(client, settings):
    """REQ-LEAD-HIST-12: a factor value can name its source, filing and grade."""
    import pandas as pd

    from stonks.store.lake import DuckDBLake

    lake = DuckDBLake(settings.lake.path)
    try:
        lake.upsert_income_statement(
            pd.DataFrame(
                [
                    {
                        "ticker": TICKERS[0],
                        "period_end": "2025-12-31",
                        "frequency": "A",
                        "filing_date": "2026-02-20",
                        "revenue": 95.0,
                        "net_income": 10.0,
                    }
                ]
            )
        )
    finally:
        lake.close()
    got = client.post(
        "/api/factors/sources",
        json={"factor": "piotroski_f", "ticker": TICKERS[0], "as_of": "2026-03-02"},
        headers=AUTH,
    )
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["statements"] == ["income_statement", "balance_sheet", "cash_flow_statement"]
    items = {s["line_item"]: s for s in body["sources"]}
    assert items["revenue"]["source"] == "vendor" and items["revenue"]["grade"]
    prices = client.post(
        "/api/factors/sources",
        json={"factor": "ROC20", "ticker": TICKERS[0], "as_of": "2026-03-02"},
        headers=AUTH,
    )
    assert prices.json() == {
        "factor_id": "ROC20",
        "ticker": TICKERS[0],
        "as_of": "2026-03-02",
        "statements": [],
        "sources": [],
    }


def test_a_factor_bench_runs_as_a_job_and_counts_every_factor(client, settings):
    """REQ-UNIV-FAC-21: many factors on one universe, each try in the ledger
    under the job that ran it."""
    from stonks.store.state import SqliteState

    body = {
        "factors": "classic,$close/Ref($close, 7) - 1", "universe_id": "fac",
        "start": "2025-09-01", "end": "2026-03-31", "horizon": 5,
    }  # fmt: skip
    path = "/api/factors/bench"
    assert client.post(path, json=body).status_code == 401
    resp = client.post(path, json=body, headers=AUTH)
    assert resp.status_code == 202, resp.text
    job = resp.json()
    assert job["kind"] == "factor_bench"
    assert _wait_job(client, job["id"])["status"] == "succeeded"
    result = client.get(f"{path}/{job['id']}/result", headers=AUTH)
    assert result.status_code == 200, result.text
    view = result.json()
    assert view["status"] == "ok" and len(view["rows"]) == 7
    assert sum(view["counts"].values()) == 7
    assert view["n_trials_family"] == 7
    row = view["rows"][0]
    assert [h["horizon"] for h in row["horizons"]] == [1, 5, 21, 63]
    assert row["description"] and row["label"] in ("alive", "reversed", "dead", "n/a")
    with SqliteState(settings.state.path) as state:
        runs = state.sql("SELECT * FROM lab_runs WHERE job_id = ?", [job["id"]])
        assert [r["id"] for r in runs] == [view["run_id"]]
        trials = state.sql("SELECT * FROM lab_trials WHERE run_id = ?", [view["run_id"]])
    assert len(trials) == 7


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"factors": "nope_nope"}, 422),
        ({"start": "2026-04-01"}, 422),
        ({"horizons": [0]}, 422),
        ({"universe_id": "nope"}, 404),
    ],
)
def test_a_bench_with_a_mistake_is_refused_before_it_queues(client, change, status):
    body = {
        "factors": "classic", "universe_id": "fac", "start": "2025-09-01", "end": "2026-03-31",
    }  # fmt: skip
    resp = client.post("/api/factors/bench", json=body | change, headers=AUTH)
    assert resp.status_code == status, resp.text
