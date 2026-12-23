"""Time training a ranking model on synthetic rows (REQ-LEAD-RANK-20).

Builds ``--features`` random factor columns for ``--names`` names over
``--years`` of weekly dates, a label that a few features carry, turns both
into per-date ranks as the learning ranker does
(:func:`stonks.features.ranking.cross_sectional_ranks`, ``rank_label``),
then fits the ranker's default model (histogram gradient boosting with its
default hyperparameters) once, plus once per ``--cv-folds`` fold, the way
a fit with the purged diagnostic does. No lake and no network: this
measures the training, not reading bars or computing the factors.

    uv run python -m tools.ranker_train_bench [--features 100 --names 1000 --years 10]

Prints the rows, the seconds to rank and to fit, the total and the peak
memory the run allocated (tracemalloc), as JSON.
"""

from __future__ import annotations

import argparse
import json
import time
import tracemalloc
from collections.abc import Sequence

import numpy as np
import pandas as pd

WEEKS_PER_YEAR = 52


def synthetic_rows(features: int, names: int, years: float, seed: int = 7) -> pd.DataFrame:
    """Rows indexed ``timestamp, ticker`` with ``f000...`` features and a
    ``label`` that the first three features carry, plus noise."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2015-01-02", periods=int(years * WEEKS_PER_YEAR), freq="W-FRI")
    index = pd.MultiIndex.from_product(
        [dates, [f"N{i:05d}.US" for i in range(names)]], names=["timestamp", "ticker"]
    )
    x = rng.normal(size=(len(index), features)).astype(np.float64)
    label = 0.02 * x[:, :3].sum(axis=1) + rng.normal(0.0, 0.1, len(index))
    frame = pd.DataFrame(x, index=index, columns=[f"f{i:03d}" for i in range(features)])
    frame["label"] = label
    return frame


def run(features: int, names: int, years: float, cv_folds: int) -> dict:
    from stonks.features.ml import make_regressor
    from stonks.features.ranking import cross_sectional_ranks, rank_label
    from stonks.strategies.examples.learning_ranker import LearningRanker

    defaults = {s.name: s.default for s in LearningRanker.parameter_spec()}
    tracemalloc.start()
    rows = synthetic_rows(features, names, years)
    columns = [c for c in rows.columns if c != "label"]
    started = time.perf_counter()
    x = cross_sectional_ranks(rows, columns).to_numpy(dtype=float)
    y = rank_label(rows["label"]).to_numpy(dtype=float)
    ranked = time.perf_counter() - started
    fits: list[float] = []
    for _ in range(1 + max(cv_folds, 0)):
        model = make_regressor(
            str(defaults["model"]),
            max_iter=int(defaults["max_iter"]),
            learning_rate=float(defaults["learning_rate"]),
            max_leaf_nodes=int(defaults["max_leaf_nodes"]),
            min_samples_leaf=int(defaults["min_samples_leaf"]),
            l2_regularization=float(defaults["l2_regularization"]),
            seed=int(defaults["seed"]),
        )
        began = time.perf_counter()
        model.fit(x, y)
        fits.append(time.perf_counter() - began)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {
        "features": features,
        "names": names,
        "weeks": int(years * WEEKS_PER_YEAR),
        "rows": len(rows),
        "seconds_rank": round(ranked, 2),
        "seconds_per_fit": [round(s, 2) for s in fits],
        "seconds_total": round(ranked + sum(fits), 2),
        "peak_mb": round(peak / 2**20, 1),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--features", type=int, default=100)
    parser.add_argument("--names", type=int, default=1000)
    parser.add_argument("--years", type=float, default=10.0)
    parser.add_argument("--cv-folds", type=int, default=3)
    args = parser.parse_args(argv)
    print(json.dumps(run(args.features, args.names, args.years, args.cv_folds)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
