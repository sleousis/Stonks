"""Two rank tests side by side (REQ-LEAD-RANK-9)."""

from __future__ import annotations

import math

import pytest

from stonks.lab.rank_test import BucketResult, PeriodStats, RankTestResult, side_by_side


def stats(period: str, yearly: float, names: float = 4.0) -> PeriodStats:
    return PeriodStats(period, "2025-01-01", "2025-12-31", yearly, yearly - 0.05, float("nan"),
                       names, 1.0, 0.01)  # type: ignore[arg-type]  # fmt: skip


def result(scale: float, n_buckets: int = 5, missing: int | None = None) -> RankTestResult:
    periods = ("whole", "first_half", "second_half")
    buckets = [
        BucketResult(j, [stats(p, scale * j) for p in periods])
        for j in range(1, n_buckets + 1)
        if j != missing
    ]
    return RankTestResult(
        status="ok", n_buckets=n_buckets, n_decisions=10, buckets=buckets,
        universe=[stats(p, scale) for p in periods],
    )  # fmt: skip


def test_rows_pair_each_bucket_and_the_universe_per_period() -> None:
    rows = side_by_side(result(0.01), result(0.02))
    assert len(rows) == 3 * 6
    whole = [r for r in rows if r.period == "whole"]
    assert [r.bucket for r in whole] == ["1", "2", "3", "4", "5", "universe"]
    assert whole[2].yearly_a == pytest.approx(0.03)
    assert whole[2].yearly_b == pytest.approx(0.06)
    assert whole[-1].excess_universe_b == pytest.approx(0.02 - 0.05)


def test_a_bucket_one_side_lacks_reads_nan() -> None:
    rows = side_by_side(result(0.01), result(0.02, missing=3))
    row = next(r for r in rows if r.period == "whole" and r.bucket == "3")
    assert row.yearly_a == pytest.approx(0.03)
    assert math.isnan(row.yearly_b)


def test_bucket_counts_must_match() -> None:
    with pytest.raises(ValueError, match="same number of buckets"):
        side_by_side(result(0.01, 5), result(0.01, 10))


def test_the_cli_prints_both_universes_and_the_trial_count(monkeypatch, tmp_path) -> None:
    import json
    from dataclasses import replace
    from types import SimpleNamespace

    from typer.testing import CliRunner

    import stonks.cli_factors as cli

    a = replace(result(0.01), universe_id="sp500", trials=3)
    b = replace(result(0.02), universe_id="stoxx", trials=4)
    calls: list[tuple[str, str]] = []

    class Fake:
        def rank_test_size(self, request):
            return 500

        def rank_test_pair(self, request, other, *, owner_id):
            calls.append((other, owner_id))
            return a, b

    monkeypatch.setattr(cli.cli_common, "service", lambda factory: (None, Fake()))
    owner = SimpleNamespace(user_id="usr_owner")
    monkeypatch.setattr(cli, "cli_principal", lambda context, user: owner)
    out = tmp_path / "pair.json"
    res = CliRunner().invoke(
        cli.app,
        ["ranktest", "ROC5", "--start", "2024-01-01", "--end", "2025-01-01",
         "--universe-id", "sp500", "--compare-universe", "stoxx", "--json", str(out)],
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    assert calls == [("stoxx", "usr_owner")]
    assert "A is sp500, B is stoxx" in res.output
    assert "rank tests of this factor so far: 3" in res.output
    assert json.loads(out.read_text(encoding="utf-8"))["second"]["universe_id"] == "stoxx"
