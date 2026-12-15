"""Shared plumbing of the pretrained adapters: options, lazy loading and a
clear message when the optional group is missing."""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from stonks.features.forecasters._weights import cached_revision
from stonks.features.forecasters.base import Forecaster, context_closes
from stonks.logging import get_logger

_log = get_logger("stonks.features.forecasters.pretrained")


class ModelUnavailableError(ImportError):
    """The model's optional packages (or its code) are not installed."""


class PretrainedForecaster(Forecaster):
    """A model with weights, loaded on first use.

    ``model_id`` is a Hugging Face id or a local folder. ``revision`` pins
    the weights to one commit (``lab verify`` reruns with the revision the
    run recorded, REQ-ADV-FCAST-16). ``local_files_only`` forbids downloads
    (weights must already be in the cache or the folder): tests always set
    it, and runs get it from ``[forecast] download_weights`` (off by
    default, REQ-ADV-FCAST-9). ``max_context`` caps the bars handed to the
    model."""

    pretrained: ClassVar[bool] = True
    default_model_id: ClassVar[str] = ""
    default_max_context: ClassVar[int] = 512

    def __init__(
        self,
        model_id: str | None = None,
        *,
        device: str = "cpu",
        local_files_only: bool = False,
        max_context: int | None = None,
        revision: str | None = None,
    ) -> None:
        self.model_id = model_id or self.default_model_id
        self.revision = revision or None
        self.device = device
        self.local_files_only = bool(local_files_only)
        self.max_context = int(max_context or self.default_max_context)
        if self.max_context < self.min_context:
            raise ValueError(f"max_context must be >= {self.min_context}")
        self._model: Any = None
        #: Seconds the first load of the weights took (``None`` until then).
        self.load_seconds: float | None = None

    def _require(self) -> None:
        reason = self.unavailable_reason()
        if reason is not None:
            raise ModelUnavailableError(reason)

    def weight_ids(self) -> tuple[str, ...]:
        """Every set of weights the model loads (Kronos adds its tokenizer)."""
        return (self.model_id,)

    def _pin(self, weight_id: str) -> str | None:
        """The revision pinned for ``weight_id`` (only the model's own)."""
        return self.revision if weight_id == self.model_id else None

    def _hub_options(self, weight_id: str) -> dict[str, Any]:
        """The keyword options a ``from_pretrained`` call takes."""
        options: dict[str, Any] = {"local_files_only": self.local_files_only}
        pin = self._pin(weight_id)
        if pin is not None:
            options["revision"] = pin
        return options

    def weights_reason(self) -> str | None:
        """Why the weights cannot load with downloads off (some are not on
        this machine), with the command that fetches them; ``None`` when
        they are all here. Looks only: no import, no network."""
        for weight_id in self.weight_ids():
            pin = self._pin(weight_id)
            if cached_revision(weight_id, pin) is None:
                at = f" at revision {pin}" if pin else ""
                return (
                    f"the weights of forecaster {self.name!r} ({weight_id}{at}) are not on "
                    "this server and downloads are off: fetch them first with "
                    f"`uv run huggingface-cli download {weight_id}`"
                )
        return None

    def _require_cached(self) -> None:
        """With downloads off, every weight must already be on this machine:
        fail fast with a plain message instead of reaching for the network
        in the middle of a decision (REQ-ADV-FCAST-9)."""
        if not self.local_files_only:
            return
        reason = self.weights_reason()
        if reason is not None:
            raise ModelUnavailableError(reason)

    def weights_identity(self) -> dict[str, Any]:
        """The model name, its weights and their revision on this machine
        (``None`` when the weights are not cached here)."""
        identity: dict[str, Any] = {
            "model": self.name,
            "model_id": self.model_id,
            "revision": cached_revision(self.model_id, self.revision),
        }
        extra = {w: cached_revision(w) for w in self.weight_ids() if w != self.model_id}
        if extra:
            identity["extra_weights"] = extra
        return identity

    def model(self) -> Any:
        """The loaded model (loads it once, and times that first load)."""
        if self._model is None:
            self._require()
            self._require_cached()
            started = time.perf_counter()
            try:
                self._model = self._load()
            except ModelUnavailableError:
                raise
            except OSError as exc:  # weights missing or unreadable: a plain refusal
                raise ModelUnavailableError(
                    f"the weights of forecaster {self.name!r} ({self.model_id}) could not be "
                    f"loaded: {exc}"
                ) from exc
            self.load_seconds = time.perf_counter() - started
            _log.info(
                "forecast.weights_loaded",
                model=self.name,
                device=self.device,
                seconds=round(self.load_seconds, 2),
            )
        return self._model

    def _load(self) -> Any:
        raise NotImplementedError

    def _closes(self, contexts: Sequence[pd.DataFrame]) -> list[np.ndarray]:
        return [context_closes(c, self.min_context)[-self.max_context :] for c in contexts]


def interpolate_levels(
    source_levels: Sequence[float], values: np.ndarray, levels: Sequence[float]
) -> np.ndarray:
    """Quantiles at ``levels`` from quantiles at ``source_levels``.

    ``values`` is ``len(source_levels) x horizon``. Levels outside the
    source range take the nearest source quantile."""
    src = np.asarray(source_levels, dtype=float)
    v = np.sort(np.asarray(values, dtype=float), axis=0)
    return np.stack(
        [np.array([np.interp(x, src, v[:, k]) for x in levels]) for k in range(v.shape[1])],
        axis=1,
    )
