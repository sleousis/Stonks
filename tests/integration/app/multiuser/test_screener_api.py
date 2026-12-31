"""Screener routes (roadmap 20.8): metrics, running a screen, saved screens
that stay with their owner, and a screen stored as a universe."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from stonks.store.lake import DuckDBLake
from stonks.universes.refresh import refresh_universe
from tests.fixtures.screener import END, seed_market

AS_OF = END.isoformat()


@pytest.fixture
def market(settings, seeded):
    with DuckDBLake(settings.lake.path) as lake:
        seed_market(lake)


def test_metrics_list(client, people):
    res = client.get("/api/screener/metrics", headers=people["vic"]["headers"])
    assert res.status_code == 200
    by_id = {m["id"]: m for m in res.json()}
    assert by_id["pe_ratio"]["group"] == "fundamental"
    assert by_id["return_12m"]["unit"] == "percent"


def test_run_a_screen(client, people, market):
    body = {
        "spec": {"sectors": ["Tech"], "filters": [{"metric": "return_12m", "min": 0.5}]},
        "as_of": AS_OF,
    }
    res = client.post("/api/screener/run", json=body, headers=people["vic"]["headers"])
    assert res.status_code == 200, res.text
    out = res.json()
    assert [r["ticker"] for r in out["rows"]] == ["AAA.US"]
    assert out["candidates"] == 2 and out["metrics"] == ["return_12m"]
    bad = client.post(
        "/api/screener/run",
        json={"spec": {"filters": [{"metric": "nope", "min": 1}]}},
        headers=people["vic"]["headers"],
    )
    assert bad.status_code == 422
    both = client.post(
        "/api/screener/run", json={"spec": {}, "screen_id": "x"}, headers=people["vic"]["headers"]
    )
    assert both.status_code == 422
    ghost = client.post(
        "/api/screener/run",
        json={"spec": {"universe_id": "ghost"}, "as_of": AS_OF},
        headers=people["vic"]["headers"],
    )
    assert ghost.status_code == 404


def test_a_screen_on_company_figures_says_when_they_last_updated(client, people, market, settings):
    """REQ-DATA-LOSS-7: a screen on a fundamental metric names the date of
    the last fundamentals update, a price-only screen names none."""
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO ingest_runs (source, kind, started_at, finished_at, status)"
            " VALUES ('eodhd', 'fundamentals', '2020-01-02 08:00:00', '2020-01-02 08:00:00', 'ok')"
        )
    vic = people["vic"]["headers"]
    figures = {"spec": {"columns": ["pe_ratio"]}, "as_of": AS_OF}
    res = client.post("/api/screener/run", json=figures, headers=vic)
    assert res.status_code == 200, res.text
    assert res.json()["data_updates"] == [
        {
            "kind": "fundamentals",
            "last_update_at": "2020-01-02T08:00:00Z",
            "max_age_days": 120,
            "stale": True,
        }
    ]
    prices = {"spec": {"columns": ["return_12m"]}, "as_of": AS_OF}
    assert client.post("/api/screener/run", json=prices, headers=vic).json()["data_updates"] == []


def test_a_universe_on_company_figures_says_when_they_last_updated(
    client, people, market, settings
):
    """REQ-DATA-LOSS-7: the universe page names the fundamentals date of a
    rule universe on company figures, never of one on prices only."""
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO ingest_runs (source, kind, started_at, finished_at, status)"
            " VALUES ('eodhd', 'fundamentals', ?, ?, 'ok')",
            [datetime.now(UTC).replace(tzinfo=None)] * 2,
        )
    alice = people["alice"]["headers"]
    for uid, metric in (("cheap", "pe_ratio"), ("moving", "return_3m")):
        res = client.post(
            "/api/screener/universes",
            json={
                "universe_id": uid,
                "spec": {"filters": [{"metric": metric, "max": 50}]},
                "refresh": False,
            },
            headers=alice,
        )
        assert res.status_code == 201, res.text
    [update] = client.get("/api/universes/cheap", headers=alice).json()["data_updates"]
    assert update["kind"] == "fundamentals" and update["stale"] is False
    assert client.get("/api/universes/moving", headers=alice).json()["data_updates"] == []


def test_saved_screens_stay_with_their_owner(client, people, market):
    alice, bob, vic = (people[n]["headers"] for n in ("alice", "bob", "vic"))
    spec = {"sort_by": "price", "limit": 1}
    made = client.post("/api/screener/screens", json={"name": "Top", "spec": spec}, headers=alice)
    assert made.status_code == 201, made.text
    sid = made.json()["id"]
    assert made.json()["spec"]["limit"] == 1
    clash = client.post("/api/screener/screens", json={"name": "Top", "spec": {}}, headers=alice)
    assert clash.status_code == 409
    assert (
        client.post(
            "/api/screener/screens", json={"name": "V", "spec": {}}, headers=vic
        ).status_code
        == 403
    )
    assert client.get(f"/api/screener/screens/{sid}", headers=bob).status_code == 404
    assert client.get("/api/screener/screens", headers=bob).json()["items"] == []
    run = client.post(
        "/api/screener/run", json={"screen_id": sid, "as_of": AS_OF}, headers=alice
    ).json()
    assert [r["ticker"] for r in run["rows"]] == ["BBB.US"]
    assert client.post("/api/screener/run", json={"screen_id": sid}, headers=bob).status_code == 404
    renamed = client.patch(
        f"/api/screener/screens/{sid}", json={"name": "Best", "spec": {"limit": 2}}, headers=alice
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Best" and renamed.json()["spec"]["limit"] == 2
    assert (
        client.patch(f"/api/screener/screens/{sid}", json={"name": "x"}, headers=bob).status_code
        == 404
    )
    assert client.delete(f"/api/screener/screens/{sid}", headers=bob).status_code == 404
    assert client.delete(f"/api/screener/screens/{sid}", headers=alice).status_code == 204
    assert client.get(f"/api/screener/screens/{sid}", headers=alice).status_code == 404


def test_another_persons_private_universe_cannot_be_screened_or_saved(
    client, settings, people, market
):
    """Found by the write sweep (REQ-QUAL-TEST-8): a screen over Bob's
    private universe (REQ-UNIV-SET-23) would show its members to Alice.
    Running, sizing, queueing or saving one reads as a missing universe."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    body = {"id": "u_bobs", "kind": "list", "spec": {"tickers": ["AAA.US"]}}
    assert client.post("/api/universes", json=body, headers=bob).status_code == 201
    spec = {"universe_id": "u_bobs"}
    for url in ("/api/screener/run", "/api/screener/size", "/api/screener/jobs"):
        resp = client.post(url, json={"spec": spec, "as_of": AS_OF}, headers=alice)
        assert resp.status_code == 404, (url, resp.text)
        assert "AAA.US" not in resp.text
    saved = client.post("/api/screener/screens", json={"name": "peek", "spec": spec}, headers=alice)
    assert saved.status_code == 404, saved.text
    mine = client.post("/api/screener/screens", json={"name": "ok", "spec": {}}, headers=alice)
    assert mine.status_code == 201, mine.text
    changed = client.patch(
        f"/api/screener/screens/{mine.json()['id']}", json={"spec": spec}, headers=alice
    )
    assert changed.status_code == 404, changed.text
    as_universe = client.post(
        "/api/screener/universes",
        json={"universe_id": "u_peek", "spec": spec, "mode": "snapshot"},
        headers=alice,
    )
    assert as_universe.status_code == 404, as_universe.text
    # A universe that does not exist gets the same words, so the answer never
    # tells Alice that Bob's is there.
    said = client.post("/api/screener/run", json={"spec": spec, "as_of": AS_OF}, headers=alice)
    ghost = client.post(
        "/api/screener/run", json={"spec": {"universe_id": "ghost"}, "as_of": AS_OF}, headers=alice
    )
    assert said.json()["detail"].replace("u_bobs", "ghost") == ghost.json()["detail"]
    # Bob screens his own universe once it has members.
    with DuckDBLake(settings.lake.path) as lake:
        refresh_universe(lake, "u_bobs", source_factory=lambda sid: None)
    own = client.post("/api/screener/run", json={"spec": spec, "as_of": AS_OF}, headers=bob)
    assert own.status_code == 200, own.text
    # An admin may too.
    ada = people["ada"]["headers"]
    seen = client.post("/api/screener/run", json={"spec": spec, "as_of": AS_OF}, headers=ada)
    assert seen.status_code == 200, seen.text


def test_save_a_screen_as_a_rule_universe(client, people, market):
    alice = people["alice"]["headers"]
    sid = client.post(
        "/api/screener/screens",
        json={"name": "Rising", "spec": {"filters": [{"metric": "return_3m", "min": 0.01}]}},
        headers=alice,
    ).json()["id"]
    res = client.post(
        "/api/screener/universes",
        json={
            "universe_id": "rising",
            "screen_id": sid,
            "start": "2024-06-03",
            "end": AS_OF,
        },
        headers=alice,
    )
    assert res.status_code == 201, res.text
    out = res.json()
    assert out["universe"]["kind"] == "rule"
    assert out["universe"]["spec"]["filters"][0]["metric"] == "return_3m"
    assert out["universe"]["description"] == "screen 'Rising'"
    job = client.app.state.services.runner.wait(out["refresh_job"]["id"], timeout=30)
    assert job.status == "succeeded", job.error
    members = client.get(
        "/api/universes/rising/members", params={"as_of": AS_OF}, headers=alice
    ).json()
    assert members["tickers"] == ["AAA.US"]
    again = client.post(
        "/api/screener/universes",
        json={"universe_id": "rising", "spec": {}, "refresh": False},
        headers=alice,
    )
    assert again.status_code == 409
    loop = client.post(
        "/api/screener/universes",
        json={"universe_id": "self", "spec": {"universe_id": "self"}},
        headers=alice,
    )
    assert loop.status_code == 422
    viewer = client.post(
        "/api/screener/universes",
        json={"universe_id": "v", "spec": {}},
        headers=people["vic"]["headers"],
    )
    assert viewer.status_code == 403


def test_save_a_snapshot_warns_about_survivorship(client, people, market):
    alice = people["alice"]["headers"]
    services = client.app.state.services
    services.screener._clock = lambda: datetime(2024, 12, 31, 12, tzinfo=UTC)
    res = client.post(
        "/api/screener/universes",
        json={
            "universe_id": "tech_now",
            "spec": {"sectors": ["Tech"]},
            "mode": "snapshot",
            "refresh": False,
        },
        headers=alice,
    )
    assert res.status_code == 201, res.text
    out = res.json()
    assert out["universe"]["kind"] == "list"
    assert out["universe"]["spec"]["tickers"] == ["AAA.US", "BBB.US"]
    assert out["refresh_job"] is None
    assert "were delisted since are missing" in out["warnings"][0]
    assert "survivorship" not in out["warnings"][0]  # plain words for people (R22)
    empty = client.post(
        "/api/screener/universes",
        json={"universe_id": "none", "spec": {"sectors": ["Nope"]}, "mode": "snapshot"},
        headers=alice,
    )
    assert empty.status_code == 422
    dated = client.post(
        "/api/screener/universes",
        json={"universe_id": "d", "spec": {}, "mode": "snapshot", "start": "2024-01-01"},
        headers=alice,
    )
    assert dated.status_code == 422


# ---- screens at scale (roadmap 20.11) ------------------------------------------------------


def test_size_says_when_to_use_the_job(client, people, market, settings):
    vic = people["vic"]["headers"]
    body = {"spec": {"sectors": ["Tech"]}, "as_of": AS_OF}
    res = client.post("/api/screener/size", json=body, headers=vic)
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["candidates"] == 2 and out["as_of"] == AS_OF
    assert out["max_candidates"] == settings.screener.max_candidates
    assert out["over_cap"] is False and out["use_job"] is False
    settings.screener.job_threshold = 1
    assert client.post("/api/screener/size", json=body, headers=vic).json()["use_job"] is True
    settings.screener.max_candidates = 1
    over = client.post("/api/screener/size", json=body, headers=vic).json()
    assert over["over_cap"] is True and over["use_job"] is False


def test_the_cap_is_a_clear_422(client, people, market, settings):
    settings.screener.max_candidates = 2
    res = client.post(
        "/api/screener/run",
        json={"spec": {"sectors": ["Tech", "Energy"]}, "as_of": AS_OF},
        headers=people["vic"]["headers"],
    )
    assert res.status_code == 422
    assert "3 candidates" in res.text and "cap of 2" in res.text


def test_a_screen_as_a_background_job(client, people, market):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    body = {
        "spec": {"sectors": ["Tech", "Energy"], "sort_by": "price", "columns": ["return_12m"]},
        "as_of": AS_OF,
    }
    res = client.post("/api/screener/jobs", json=body, headers=alice)
    assert res.status_code == 202, res.text
    job_id = res.json()["id"]
    assert res.json()["kind"] == "screen_run"
    job = client.app.state.services.runner.wait(job_id, timeout=30)
    assert job.status == "succeeded", job.error
    assert job.progress == 1.0
    out = client.get(f"/api/screener/jobs/{job_id}/result", headers=alice)
    assert out.status_code == 200, out.text
    assert [r["ticker"] for r in out.json()["rows"]] == ["BBB.US", "AAA.US", "CCC.US"]
    assert out.json()["metrics"] == ["price", "return_12m"]
    # another person's job is missing
    assert client.get(f"/api/screener/jobs/{job_id}/result", headers=bob).status_code == 404
    # a saved screen by id, and someone else's saved screen is a 404 at submit
    sid = client.post(
        "/api/screener/screens", json={"name": "Top", "spec": {"limit": 1}}, headers=alice
    ).json()["id"]
    queued = client.post("/api/screener/jobs", json={"screen_id": sid}, headers=alice)
    assert queued.status_code == 202
    assert (
        client.post("/api/screener/jobs", json={"screen_id": sid}, headers=bob).status_code == 404
    )


def test_a_job_over_the_cap_fails_with_the_message(client, people, market, settings):
    settings.screener.max_candidates = 1
    alice = people["alice"]["headers"]
    res = client.post("/api/screener/jobs", json={"spec": {}, "as_of": AS_OF}, headers=alice)
    job = client.app.state.services.runner.wait(res.json()["id"], timeout=30)
    assert job.status == "failed" and "cap of 1" in (job.error or "")
    result = client.get(f"/api/screener/jobs/{job.id}/result", headers=alice)
    assert result.status_code == 409


def test_a_repeat_run_comes_from_the_cache(client, people, market):
    vic = people["vic"]["headers"]
    body = {"spec": {"sort_by": "price"}, "as_of": AS_OF}
    first = client.post("/api/screener/run", json=body, headers=vic).json()
    assert first["cached"] is False
    again = client.post("/api/screener/run", json=body, headers=vic).json()
    assert again["cached"] is True and again["rows"] == first["rows"]
    other_day = client.post(
        "/api/screener/run", json={**body, "as_of": "2024-12-30"}, headers=vic
    ).json()
    assert other_day["cached"] is False


def test_screens_default_to_the_first_portfolio_currency(client, people, market):
    """Owner UNIV3: money metrics compare in the person's first portfolio
    currency unless the screen names another (REQ-UNIV-SCR-9)."""
    alice = people["alice"]["headers"]
    first = client.post(
        "/api/portfolios", json={"name": "Euro", "base_currency": "EUR"}, headers=alice
    )
    assert first.status_code == 201, first.text
    client.post("/api/portfolios", json={"name": "Dollar", "base_currency": "USD"}, headers=alice)
    body = {"spec": {"sectors": ["Tech"], "columns": ["price"]}, "as_of": AS_OF}
    mine = client.post("/api/screener/run", json=body, headers=alice).json()
    assert mine["base_currency"] == "EUR"
    named = {"spec": {**body["spec"], "base_currency": "USD"}, "as_of": AS_OF}
    assert client.post("/api/screener/run", json=named, headers=alice).json()["base_currency"] == (
        "USD"
    )
    # no portfolio: each row keeps its own currency
    vic = client.post("/api/screener/run", json=body, headers=people["vic"]["headers"]).json()
    assert vic["base_currency"] is None


def test_the_first_portfolio_wins_a_same_second_tie(client, people, market, settings):
    """created_at has one-second resolution, so two portfolios made in the
    same second tie; the one made first still sets the currency, whatever
    their random ids sort to (REQ-UNIV-SCR-9)."""
    alice = people["alice"]["headers"]
    for name, currency in (("Euro", "EUR"), ("Dollar", "USD")):
        res = client.post(
            "/api/portfolios", json={"name": name, "base_currency": currency}, headers=alice
        )
        assert res.status_code == 201, res.text
    con = sqlite3.connect(settings.state.path)
    try:
        # the same second for both, and ids that sort the later one first
        con.execute("UPDATE portfolios SET created_at = '2026-01-02T03:04:05+00:00'")
        con.execute("UPDATE portfolios SET id = 'pf_zz' WHERE name = 'Euro'")
        con.execute("UPDATE portfolios SET id = 'pf_aa' WHERE name = 'Dollar'")
        con.commit()
    finally:
        con.close()
    body = {"spec": {"sectors": ["Tech"], "columns": ["price"]}, "as_of": AS_OF}
    assert client.post("/api/screener/run", json=body, headers=alice).json()["base_currency"] == (
        "EUR"
    )


def test_a_screen_too_slow_for_a_request_asks_for_the_job(client, people, market, settings):
    """REQ-UNIV-XC-2: refused with a reason, and the job has no such limit."""
    settings.screener.request_seconds = 0.000001
    vic = people["vic"]["headers"]
    body = {"spec": {"sort_by": "return_12m"}, "as_of": AS_OF}
    for path in ("run", "size"):
        res = client.post(f"/api/screener/{path}", json=body, headers=vic)
        assert res.status_code == 409, res.text
        assert res.json()["code"] == "needs_job"
        assert "background job" in res.json()["detail"]
    queued = client.post("/api/screener/jobs", json=body, headers=vic)
    job = client.app.state.services.runner.wait(queued.json()["id"], timeout=30)
    assert job.status == "succeeded", job.error


def test_the_saved_screens_cap_is_a_plain_409(client, people, market, monkeypatch):
    from stonks.app import screener as module

    monkeypatch.setattr(module, "MAX_SCREENS", 1)
    alice = people["alice"]["headers"]
    first = client.post("/api/screener/screens", json={"name": "A", "spec": {}}, headers=alice)
    assert first.status_code == 201
    over = client.post("/api/screener/screens", json={"name": "B", "spec": {}}, headers=alice)
    assert over.status_code == 409
    assert "at most 1 saved screens" in over.json()["detail"]


def test_preset_screens_are_listed_and_run(client, people, market):
    """REQ-UNIV-SCR-21: named presets open as specs the run route takes."""
    vic = people["vic"]["headers"]
    res = client.get("/api/screener/presets", headers=vic)
    assert res.status_code == 200, res.text
    presets = {p["id"]: p for p in res.json()}
    assert {"value", "momentum", "quality", "new_highs"} <= set(presets)
    for p in presets.values():
        assert p["name"] and p["description"]
        ran = client.post(
            "/api/screener/run", json={"spec": p["spec"], "as_of": AS_OF}, headers=vic
        )
        assert ran.status_code == 200, (p["id"], ran.text)


# ---- should rows (REQ-UNIV-SCR-13, -14, -19, -25) ----------------------------------------


def test_new_bars_drop_the_cached_result(client, people, settings, market):
    """REQ-UNIV-SCR-13: a write of bars inside cache_seconds is seen."""
    from tests.fixtures.screener import seed_path

    vic = people["vic"]["headers"]
    body = {"spec": {"sort_by": "price"}, "as_of": AS_OF}
    first = client.post("/api/screener/run", json=body, headers=vic).json()
    assert client.post("/api/screener/run", json=body, headers=vic).json()["cached"] is True
    with DuckDBLake(settings.lake.path) as lake:
        seed_path(lake, "BBB.US", 50.0, 70.0)
    fresh = client.post("/api/screener/run", json=body, headers=vic).json()
    assert fresh["cached"] is False
    assert fresh["rows"] != first["rows"]


def test_a_result_says_how_fresh_its_data_is_and_why_it_is_empty(client, people, market):
    """REQ-UNIV-SCR-14 and -25."""
    body = {
        "spec": {"filters": [{"metric": "return_12m", "min": 5}], "columns": ["pe_ratio"]},
        "as_of": AS_OF,
    }
    out = client.post("/api/screener/run", json=body, headers=people["vic"]["headers"]).json()
    assert out["matched"] == 0
    assert out["filter_drops"] == [{"metric": "return_12m", "removed": out["candidates"]}]
    assert out["last_bar_date"] == AS_OF
    assert out["last_statement_date"] == "2024-09-30"
    assert out["warnings"] == []


def test_a_failed_screen_is_plain_with_the_raw_error_for_admins(
    client, people, market, monkeypatch
):
    """REQ-UNIV-SCR-25: a plain sentence for everyone, the raw error for admins."""
    import duckdb

    def broken(*args, **kwargs):
        raise duckdb.IOException("raw failure at /secret/path")

    monkeypatch.setattr("stonks.app.screener.run_screen", broken)
    body = {"spec": {"sort_by": "price"}, "as_of": AS_OF}
    vic = client.post("/api/screener/run", json=body, headers=people["vic"]["headers"])
    assert vic.status_code == 500
    problem = vic.json()
    assert problem["code"] == "screen_failed"
    assert "could not be read" in problem["detail"]
    assert "secret" not in vic.text
    ada = client.post("/api/screener/run", json=body, headers=people["ada"]["headers"]).json()
    assert "raw failure" in ada["error_detail"]


def test_screen_rows_go_to_a_watchlist_in_one_action(client, people):
    """REQ-UNIV-SCR-19: add the picked rows, or all of them, at once."""
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    made = client.post(
        "/api/watchlists", json={"name": "Picks", "tickers": ["BBB.US"]}, headers=alice
    ).json()
    added = client.post(
        f"/api/watchlists/{made['id']}/tickers",
        json={"tickers": ["aaa.us", "BBB.US", "CCC.US"]},
        headers=alice,
    )
    assert added.status_code == 200, added.text
    assert added.json()["added"] == 2
    assert added.json()["watchlist"]["tickers"] == ["BBB.US", "AAA.US", "CCC.US"]
    theirs = client.post(
        f"/api/watchlists/{made['id']}/tickers", json={"tickers": ["X.US"]}, headers=bob
    )
    assert theirs.status_code == 404
    viewer = client.post(
        f"/api/watchlists/{made['id']}/tickers",
        json={"tickers": ["X.US"]},
        headers=people["vic"]["headers"],
    )
    assert viewer.status_code == 403
    empty = client.post(
        f"/api/watchlists/{made['id']}/tickers", json={"tickers": []}, headers=alice
    )
    assert empty.status_code == 422


def test_metric_ranges(client, people, market):
    """REQ-UNIV-SCR-20: the lowest and highest value next to a filter."""
    vic = people["vic"]["headers"]
    body = {
        "spec": {"sectors": ["Tech"], "filters": [{"metric": "return_12m", "min": 0.5}]},
        "metrics": ["return_12m", "return_12m", "price"],
        "as_of": AS_OF,
    }
    res = client.post("/api/screener/ranges", json=body, headers=vic)
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["candidates"] == 2
    assert [r["metric"] for r in out["ranges"]] == ["return_12m", "price"]
    assert out["ranges"][0]["min"] < 0.5 < out["ranges"][0]["max"]
    ran = client.post(
        "/api/screener/run", json={k: body[k] for k in ("spec", "as_of")}, headers=vic
    )
    assert ran.json()["metric_ranges"] == out["ranges"][:1]
    for metrics in ([], ["nope"], ["price"] * 21):
        bad = client.post("/api/screener/ranges", json=body | {"metrics": metrics}, headers=vic)
        assert bad.status_code == 422
    assert client.post("/api/screener/ranges", json=body).status_code == 401
