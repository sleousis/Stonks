"""Walk-forward settings, a leaf module.

Pydantic only at import, so :mod:`stonks.config` loads them without the
backtester, pandas or scipy (performance plan row 4). The methods import
their helpers from :mod:`stonks.lab.survival.walk_forward`, which
re-exports :class:`WalkForwardConfig`.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.core.interval import Interval

if TYPE_CHECKING:  # pragma: no cover
    from stonks.lab.survival.walk_forward import WalkForwardFold


class WalkForwardConfig(BaseModel):
    """Walk-forward settings. ``test_days=None`` splits the dataset's
    validation window evenly over the folds;
    ``train_days=None`` means "everything before the first test window"."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    n_splits: int = Field(default=4, ge=1)
    test_days: int | None = Field(default=None, ge=1)
    train_days: int | None = Field(default=None, ge=1)
    anchored: bool = False
    #: Backtest statistic scored on each test window; 0 is neutral for all.
    metric: Literal["sharpe", "cagr", "final_return"] = "sharpe"
    min_positive_share: float = Field(default=0.5, ge=0.0, le=1.0)
    min_mean_score: float = 0.0
    #: Minimum walk-forward efficiency (OOS / IS annualised return);
    #: ``None`` turns the gate off. Davey's useful range is 0.3–1.0.
    min_wfe: float | None = Field(default=0.5, ge=0.0, le=1.0)
    #: Also run the train × test matrix (see the module doc).
    matrix: bool = False
    matrix_train_bars: tuple[int, ...] = Field(default=(504, 756, 1008), min_length=1)
    matrix_test_bars: tuple[int, ...] = Field(default=(126, 252), min_length=1)
    matrix_min_pass_share: float = Field(default=2 / 3, ge=0.0, le=1.0)
    #: Worker processes for the folds; ``None`` means
    #: ``lab.parallel.default_max_workers()``, 1 runs them in-process.
    max_workers: int | None = Field(default=None, ge=1)
    #: Root seed of the per-fold global RNG seeds (``lab.parallel``).
    seed: int | None = 0

    def resolved_test_days(self, val_window: tuple[date, date]) -> int:
        """``test_days``, or the dataset's validation window split evenly
        over the folds — so the OOS windows cover the same days the
        runner's own tuning never saw."""
        if self.test_days is not None:
            return self.test_days
        val_start, val_end = val_window
        return max(1, ((val_end - val_start).days + 1) // self.n_splits)

    def folds_for(self, dataset: Any, strategy: Any = None) -> list[WalkForwardFold]:
        """The folds this config lays over ``dataset``'s full window, with
        the embargo ``strategy`` needs on ``dataset``."""
        from stonks.lab.dataset import scoring_window
        from stonks.lab.survival.walk_forward import (
            _embargo_days,
            _embargo_sessions,
            _window_sessions,
            session_walk_forward_folds,
            walk_forward_folds,
        )

        sessions = _window_sessions(dataset)
        if sessions:
            val_start, val_end = scoring_window(dataset, strategy)
            n_val = sum(1 for s in sessions if val_start <= s <= val_end)
            return session_walk_forward_folds(
                sessions,
                n_splits=self.n_splits,
                test_sessions=self.test_days or max(1, n_val // self.n_splits),
                train_sessions=self.train_days,
                anchored=self.anchored,
                embargo_sessions=_embargo_sessions(dataset, strategy),
            )
        return walk_forward_folds(
            dataset.start,
            dataset.end,
            n_splits=self.n_splits,
            test_days=self.resolved_test_days(scoring_window(dataset, strategy)),
            train_days=self.train_days,
            anchored=self.anchored,
            embargo_days=_embargo_days(dataset, strategy),
        )

    def matrix_cells(
        self, dataset: Any, strategy: Any = None
    ) -> list[tuple[int, int, list[WalkForwardFold]]]:
        """``(train_bars, test_bars, folds)`` for every matrix cell that
        fits ``dataset``; cells that do not fit are left out."""
        from stonks.lab.survival.walk_forward import (
            _embargo_days,
            _embargo_sessions,
            _window_sessions,
            bars_to_calendar_days,
            bars_to_sessions,
            session_walk_forward_folds,
            walk_forward_folds,
        )

        interval = getattr(dataset, "interval", Interval.DAY_1)
        embargo = _embargo_days(dataset, strategy)
        sessions = _window_sessions(dataset)
        cells = []
        for train_bars in self.matrix_train_bars:
            for test_bars in self.matrix_test_bars:
                try:
                    if sessions:
                        folds = session_walk_forward_folds(
                            sessions,
                            n_splits=self.n_splits,
                            test_sessions=bars_to_sessions(test_bars, interval),
                            train_sessions=bars_to_sessions(train_bars, interval),
                            anchored=self.anchored,
                            embargo_sessions=_embargo_sessions(dataset, strategy),
                        )
                        cells.append((train_bars, test_bars, folds))
                        continue
                    folds = walk_forward_folds(
                        dataset.start,
                        dataset.end,
                        n_splits=self.n_splits,
                        test_days=bars_to_calendar_days(test_bars, interval),
                        train_days=bars_to_calendar_days(train_bars, interval),
                        anchored=self.anchored,
                        embargo_days=embargo,
                    )
                except ValueError:
                    continue
                cells.append((train_bars, test_bars, folds))
        return cells
