"""The ranking model training bench runs on a small set (REQ-LEAD-RANK-20)."""

from __future__ import annotations

from tools.ranker_train_bench import run, synthetic_rows


def test_synthetic_rows_have_every_feature_and_a_label():
    rows = synthetic_rows(4, 6, 0.2)
    assert list(rows.columns) == ["f000", "f001", "f002", "f003", "label"]
    assert len(rows) == 6 * int(0.2 * 52)


def test_the_bench_fits_and_reports_its_time():
    out = run(features=5, names=30, years=0.5, cv_folds=1)
    assert out["rows"] == 30 * 26
    assert len(out["seconds_per_fit"]) == 2
    assert out["seconds_total"] >= out["seconds_rank"]
    assert out["peak_mb"] > 0
