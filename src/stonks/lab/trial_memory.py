"""The finished trials of a lab run that a restart parked (REQ-OPS-CD-49).

The trial ledger keeps each trial's params, seed and score, but the tuner,
PBO and the deflated Sharpe also need its per-bar returns. So while a lab run
may be asked to park, :class:`TrialMemory` keeps every finished trial, and
:meth:`TrialMemory.save` writes them beside the trial matrices when it does.
After the start :func:`stonks.lab.tuning.base.evaluate_candidates` looks each
candidate up by its params and seed and scores only the ones it does not
know. Every tuner here is deterministic, so it proposes the same candidates,
is told the same scores and ends with the same winner as a run with no
restart.

:class:`RunParking` is how the job layer tells :class:`~stonks.lab.runner.LabRunner`
about the restart without the lab importing the app.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from stonks.core.protocols import TrialOutcome
from stonks.logging import get_logger

__all__ = ["RunParking", "TrialMemory", "same_search"]

_log = get_logger("stonks.lab.trial_memory")

_SUFFIX = ".resume.npz"
#: A parked run's trials nobody came back for (its job was cancelled) are
#: deleted after this long.
_KEEP_SECONDS = 30 * 24 * 3600.0

#: What must be unchanged in the manifest for old scores to still hold: the
#: data the trials read, how they were simulated and what was searched.
_SEARCH_PARTS = (
    "data_fingerprint",
    "dataset",
    "costs",
    "backtest",
    "lots",
    "shorting",
    "recipe",
)


@dataclass
class RunParking:
    """How a run that stops for a restart keeps its trials."""

    #: Whether the app asked the run to park.
    asked: Callable[[], bool]
    #: Told the ledger run id once its trials are saved.
    parked: Callable[[str], None]
    #: The ledger run to go on with, ``None`` for a fresh start.
    resume_run_id: str | None = None
    #: Held around the search, so a trial under way finishes first.
    whole_trials: Callable[[], AbstractContextManager[Any]] = field(default=nullcontext)


def _key(params: Mapping[str, Any], seed: int | None) -> str:
    return json.dumps([dict(params), seed], sort_keys=True, default=repr)


class TrialMemory:
    """Finished trials by params and seed. ``interrupted`` says whether the
    run was asked to stop: a trial that fails then may have failed because of
    the stop, so it is not kept and runs again."""

    def __init__(self, interrupted: Callable[[], bool] = lambda: False) -> None:
        self._interrupted = interrupted
        self._trials: dict[str, TrialOutcome] = {}
        #: Told the trials :meth:`known` handed out, with their seeds.
        self.on_reuse: Callable[[Sequence[TrialOutcome], Sequence[int | None]], None] | None = None

    def __len__(self) -> int:
        return len(self._trials)

    def keep(self, outcome: TrialOutcome, seed: int | None) -> None:
        if outcome.status != "ok" and self._interrupted():
            return
        self._trials[_key(outcome.params, seed)] = outcome

    def known(
        self, candidates: Sequence[Mapping[str, Any]], seeds: Sequence[int | None]
    ) -> dict[int, TrialOutcome]:
        """``index -> outcome`` of the candidates that already ran."""
        found: dict[int, TrialOutcome] = {}
        for i, (params, seed) in enumerate(zip(candidates, seeds, strict=True)):
            outcome = self._trials.get(_key(params, seed))
            if outcome is not None:
                found[i] = outcome.with_params(dict(params))
        if found and self.on_reuse is not None:
            self.on_reuse(list(found.values()), [seeds[i] for i in found])
        return found

    # ---- on disk --------------------------------------------------------------

    @staticmethod
    def path(folder: Path, run_id: str) -> Path:
        return folder / f"{run_id}{_SUFFIX}"

    def save(self, folder: Path, run_id: str) -> None:
        """Write every kept trial to ``folder`` in one step (a crash leaves
        the old file or the new one, never half of one)."""
        folder.mkdir(parents=True, exist_ok=True)
        _drop_old(folder)
        arrays: dict[str, np.ndarray] = {}
        meta: list[dict[str, Any]] = []
        for i, (key, t) in enumerate(self._trials.items()):
            meta.append(
                {
                    "key": key,
                    "score": float(t.score),
                    "status": t.status,
                    "error": t.error,
                    "metrics": None
                    if t.metrics is None
                    else {k: float(v) for k, v in t.metrics.items()},
                    "n_trades": None if t.n_trades is None else int(t.n_trades),
                }
            )
            if t.returns is not None:
                arrays[f"returns_{i}"] = np.asarray(t.returns)
            if t.index is not None:
                arrays[f"index_{i}"] = np.asarray(t.index)
        target = self.path(folder, run_id)
        part = target.with_name(f"{target.name}.part")
        with part.open("wb") as out:
            np.savez_compressed(out, meta=np.array(json.dumps(meta)), **arrays)  # type: ignore[arg-type]
        os.replace(part, target)

    def load(self, folder: Path, run_id: str) -> int:
        """Read the trials a parked run saved; how many there are (0 when
        there is no file or it cannot be read: every trial then runs again)."""
        target = self.path(folder, run_id)
        if not target.exists():
            return 0
        try:
            with np.load(target, allow_pickle=False) as data:
                for i, row in enumerate(json.loads(str(data["meta"]))):
                    self._trials[row["key"]] = TrialOutcome(
                        params=json.loads(row["key"])[0],
                        score=float(row["score"]),
                        returns=data.get(f"returns_{i}"),
                        index=data.get(f"index_{i}"),
                        status=row["status"],
                        error=row["error"],
                        metrics=row["metrics"],
                        n_trades=row["n_trades"],
                    )
        except Exception as exc:  # a broken file only costs the trials again
            _log.warning("lab.resume.unreadable", run_id=run_id, error=str(exc))
            self._trials.clear()
        return len(self._trials)

    @classmethod
    def forget(cls, folder: Path, run_id: str) -> None:
        """Delete a parked run's file, once the run is over."""
        try:
            cls.path(folder, run_id).unlink(missing_ok=True)
        except OSError as exc:
            _log.warning("lab.resume.delete_failed", run_id=run_id, error=str(exc))


def _drop_old(folder: Path) -> None:
    cutoff = time.time() - _KEEP_SECONDS
    for path in folder.glob(f"*{_SUFFIX}"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:  # another run's file, gone or in use
            continue


def same_search(before: Mapping[str, Any], now: Mapping[str, Any]) -> bool:
    """Whether a run with manifest ``now`` may reuse the scores of the parked
    run ``before``: the same data, simulation and search. New code does not
    count (a restart usually brings some); the resumed run's manifest says
    which code scored the first trials. A manifest with no data fingerprint
    proves nothing, so nothing is reused."""
    if not before.get("data_fingerprint") or not now.get("data_fingerprint"):
        return False
    return all(_plain(before.get(p)) == _plain(now.get(p)) for p in _SEARCH_PARTS)


def _plain(value: Any) -> Any:
    return json.dumps(value, sort_keys=True, default=str)
