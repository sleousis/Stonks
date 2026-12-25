"""Retention and quarantined bars over the API (REQ-QUAL-PRIV-2,
REQ-DATA-QUAL-12, Owner DATA3): only admins run retention or release a
quarantined bar, and a release is audited."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState


def _quarantine(settings) -> int:
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO quarantined_bars (ticker, timestamp, interval, open, high, low, close,"
            " adj_close, volume, reasons, source, quarantined_at)"
            " VALUES ('ZZQ.US', ?, '1d', 5, 5, 5, 5, 5, 10, 'spike,gap', 'fake', ?)",
            [datetime(2026, 1, 5), datetime(2026, 1, 6)],
        )
        return int(lake.con.execute("SELECT max(id) FROM quarantined_bars").fetchone()[0])


def test_the_retention_table_and_a_run(client, people):
    ada, alice = people["ada"]["headers"], people["alice"]["headers"]
    table = client.get("/api/ops/retention", headers=ada)
    assert table.status_code == 200, table.text
    rules = {r["rule"]: r for r in table.json()}
    assert rules["audit_log"]["keep"] == "at least 10 years"
    assert client.post("/api/ops/retention", json={}, headers=alice).status_code == 403
    run = client.post("/api/ops/retention", json={"dry_run": True}, headers=ada)
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["dry_run"] is True
    assert {r["rule"]: r["status"] for r in body["rules"]}["quarantined_bars"] == "done"


def test_only_admins_release_a_quarantined_bar_with_a_reason(client, settings, people):
    ada, alice = people["ada"]["headers"], people["alice"]["headers"]
    bar_id = _quarantine(settings)
    listed = client.get("/api/data/quarantine?ticker=ZZQ.US", headers=alice)
    assert listed.status_code == 200, listed.text
    page = listed.json()
    assert page["total"] == 1
    assert page["items"][0]["reasons"] == ["spike", "gap"]
    url = f"/api/data/quarantine/{bar_id}/release"
    assert client.post(url, json={"reason": "a real crash"}, headers=alice).status_code == 403
    assert client.post(url, json={"reason": ""}, headers=ada).status_code == 422
    done = client.post(url, json={"reason": "a real crash"}, headers=ada)
    assert done.status_code == 200, done.text
    assert done.json()["release_reason"] == "a real crash"
    assert client.post(url, json={"reason": "again"}, headers=ada).status_code == 409
    missing = client.post(
        "/api/data/quarantine/999999/release", json={"reason": "x y z"}, headers=ada
    )
    assert missing.status_code == 404
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT actor FROM audit_log WHERE action = 'quarantine.released'")
    assert len(rows) == 1


def test_the_checks_are_counted_per_day(client, settings, people):
    """REQ-DATA-QUAL-15: prices set aside and series warnings, day by day."""
    viewer = people["alice"]["headers"]
    today = datetime.now(UTC).replace(tzinfo=None, hour=12, minute=0, second=0, microsecond=0)
    yesterday, long_ago = today - timedelta(days=1), today - timedelta(days=200)
    with DuckDBLake(settings.lake.path) as lake:
        for at, reasons in (
            (today, "price_spike"),
            (today, "price_spike,close_out_of_range"),
            (yesterday, "missing_price"),
            (long_ago, "missing_price"),
        ):
            lake.con.execute(
                "INSERT INTO quarantined_bars (ticker, timestamp, interval, reasons,"
                " quarantined_at) VALUES ('ZZQ.US', ?, '1d', ?, ?)",
                [datetime(2026, 1, 5), reasons, at],
            )
        for at, warnings in (
            (today, '{"calendar_gap": 2, "flat_prices": 1}'),
            (today, '{"calendar_gap": 1}'),
            (today, "{}"),
            (long_ago, '{"calendar_gap": 9}'),
        ):
            run = lake.open_ingest_run("fake", "prices")
            lake.con.execute(
                "UPDATE ingest_runs SET started_at = ?, quality_json = ? WHERE id = ?",
                [at, f'{{"bars_checked": 5, "warnings": {warnings}}}', run],
            )
    got = client.get("/api/data/quality/days", headers=viewer)
    assert got.status_code == 200, got.text
    assert got.json() == [
        {
            "day": today.date().isoformat(),
            "set_aside": 2,
            "reasons": {"close_out_of_range": 1, "price_spike": 2},
            "warnings": 4,
            "warning_codes": {"calendar_gap": 3, "flat_prices": 1},
        },
        {
            "day": yesterday.date().isoformat(),
            "set_aside": 1,
            "reasons": {"missing_price": 1},
            "warnings": 0,
            "warning_codes": {},
        },
    ]
    one = client.get("/api/data/quality/days?days=1", headers=viewer).json()
    assert [d["day"] for d in one] == [today.date().isoformat()]
    assert client.get("/api/data/quality/days?days=0", headers=viewer).status_code == 422


def _flag(lake: DuckDBLake, ticker: str, detail: str) -> None:
    lake.replace_statement_flags(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "period_end": date(2024, 12, 31),
                    "frequency": "A",
                    "check_id": "balance_identity",
                    "severity": "error",
                    "detail": detail,
                    "flagged_at": datetime(2026, 1, 6),
                }
            ]
        ),
        tickers=[ticker],
    )


def test_everyone_reads_the_flags_and_only_an_admin_reviews_one(client, settings, people):
    """REQ-DATA-QUAL-17: the review has a reason, is audited, survives the
    next audit, and ends when the flag's figures change."""
    ada, alice = people["ada"]["headers"], people["alice"]["headers"]
    with DuckDBLake(settings.lake.path) as lake:
        _flag(lake, "ZZQ.US", "assets 1000 against 500")
        _flag(lake, "ZZR.US", "assets 10 against 5")
    listed = client.get("/api/statements/flags", headers=alice)
    assert listed.status_code == 200, listed.text
    assert [(f["ticker"], f["reviewed_at"]) for f in listed.json()["items"]] == [
        ("ZZQ.US", None),
        ("ZZR.US", None),
    ]
    url = "/api/statements/flags/review"
    key = {
        "ticker": "ZZQ.US",
        "period_end": "2024-12-31",
        "frequency": "A",
        "check_id": "balance_identity",
    }
    assert client.post(url, json={**key, "reason": "a bank"}, headers=alice).status_code == 403
    for empty in ("", "    "):
        refused = client.post(url, json={**key, "reason": empty}, headers=ada)
        assert refused.status_code == 422
    other = {**key, "check_id": "nope", "reason": "a bank"}
    assert client.post(url, json=other, headers=ada).status_code == 404
    done = client.post(url, json={**key, "reason": " a bank "}, headers=ada)
    assert done.status_code == 200, done.text
    assert done.json()["review_reason"] == "a bank"
    assert done.json()["reviewed_at"]

    def shown(**params) -> list[str]:
        page = client.get("/api/statements/flags", params=params, headers=alice).json()
        assert page["total"] == len(page["items"])
        return [f["ticker"] for f in page["items"]]

    assert shown() == ["ZZR.US"]
    assert shown(include_reviewed=True) == ["ZZQ.US", "ZZR.US"]
    with DuckDBLake(settings.lake.path) as lake:
        _flag(lake, "ZZQ.US", "assets 1000 against 500")  # the next ingest, same figures
    assert shown() == ["ZZR.US"]
    with DuckDBLake(settings.lake.path) as lake:
        _flag(lake, "ZZQ.US", "assets 1000 against 700")  # restated: a new finding
        # a review never hides the period from readers that skip flagged ones
        assert len(lake.get_statement_flags("ZZQ.US", severity="error")) == 1
    assert shown() == ["ZZQ.US", "ZZR.US"]
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT * FROM audit_log WHERE action = 'statement_flag.reviewed'")
    assert "a bank" in row["details_json"]
    assert row["actor"] != ""
