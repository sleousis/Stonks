"""A code strategy as the server sees it: a proxy over the sandbox.

:func:`sandboxed_strategy_class` starts a sandbox session for a user module
and builds a :class:`SandboxedStrategy` subclass named like the user's
class, under the user's module name. The backtester, the lab, the registry
and the tick use it like any strategy; every call runs in the worker.

What comes back is checked here, in the server: parameter specs and
metadata go through ``BaseStrategy``'s own checks, a score must be a finite
number or ``None``, orders are rebuilt as :class:`~stonks.core.types.Order`
(which validates itself), and a saved artifact may only name files inside
its own directory.

The worker's data handle reaches only the reads in :data:`LAKE_READS` (and
any ``get_*`` method) of the lake the caller passed, so a code strategy
sees the same point-in-time data as a built-in one and nothing else: no
SQL, no writes, no connection.
"""

from __future__ import annotations

import base64
import copy
import dataclasses
import json
import math
import re
import threading
import weakref
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar, cast, get_args

from stonks.core.params import ParameterSpec, ParamKind, ParamSpace
from stonks.core.types import AssetClass, Features, Order, Portfolio
from stonks.sandbox.base import CodeSandbox, LakeReader, SandboxError, SandboxSession
from stonks.strategies.base import BaseStrategy

__all__ = ["LAKE_READS", "SandboxedStrategy", "lake_reader", "sandboxed_strategy_class"]

#: Lake reads a code strategy may make besides ``get_*`` methods.
LAKE_READS: frozenset[str] = frozenset(
    {
        "members_as_of",
        "members_between",
        "universe_ids",
        "fund_holdings",
        "funds_with_holdings",
        "borrow_rate",
        "bar_tickers",
        "bar_first_stamps",
        "instrument_sectors",
        "tickers",
    }
)
_GET = re.compile(r"^get_[a-z0-9_]{1,60}$")
_ASSET_CLASSES = frozenset(get_args(AssetClass))
_ORDER_FIELDS = frozenset(f.name for f in dataclasses.fields(Order))
_MAX_LOAD_BYTES = 256 * 1024 * 1024


def lake_reader(lake: Any) -> LakeReader:
    """The server side of the worker's read-only data handle over ``lake``."""

    def read(method: str, args: list[Any], kwargs: dict[str, Any]) -> Any:
        if not (_GET.match(method) or method in LAKE_READS):
            raise PermissionError(f"the data handle has no {method!r} read")
        if lake is None:
            raise PermissionError("no data is available to this call")
        fn = getattr(lake, method, None)
        if not callable(fn):
            raise AttributeError(f"the data has no {method!r} read")
        return fn(*args, **kwargs)

    return read


class _Host:
    """One worker per code strategy class, started again after a timeout
    or a crash. Calls are serialized; instances are ids in the worker."""

    def __init__(
        self, sandbox: CodeSandbox, file: Path, module_name: str, fit_timeout: float
    ) -> None:
        self.sandbox = sandbox
        self.fit_timeout = fit_timeout
        self.file = file
        self.module_name = module_name
        self.lock = threading.RLock()
        self.session: SandboxSession = sandbox.open(file, module_name)
        self.generation = 0
        self._dropped: list[int] = []

    def ensure(self) -> int:
        with self.lock:
            if not self.session.alive:
                self.session.close()
                self.session = self.sandbox.open(self.file, self.module_name)
                self.generation += 1
                self._dropped.clear()
            return self.generation

    def call(
        self,
        op: str,
        payload: dict[str, Any],
        *,
        lake: LakeReader | None = None,
        timeout: float | None = None,
    ) -> Any:
        with self.lock:
            dropped, self._dropped = self._dropped, []
            for iid in dropped:
                if self.session.alive:
                    self.session.call("drop", {"iid": iid})
            return self.session.call(op, payload, lake=lake, timeout=timeout)

    def drop_later(self, generation: int, iid: int) -> None:
        # Runs from a finalizer, maybe mid-call on this thread: never send here.
        if generation == self.generation:
            self._dropped.append(iid)


def _tickers(sent: Any) -> tuple[str, ...]:
    """The names in a list the worker sent. Anything else is none."""
    return tuple(t for t in (sent if isinstance(sent, list) else []) if isinstance(t, str) and t)


class SandboxedStrategy(BaseStrategy):
    """Base of the proxy classes :func:`sandboxed_strategy_class` builds."""

    _host: ClassVar[_Host]
    _spec: ClassVar[tuple[ParameterSpec, ...]] = ()
    _fits: ClassVar[bool] = False
    #: Scores run in the worker, never in tick worker processes.
    parallel_scoring: ClassVar[bool] = False

    @classmethod
    def parameter_spec(cls) -> ParamSpace:
        return list(cls._spec)

    def __init__(self, params: Mapping[str, Any]) -> None:
        super().__init__(params)
        host = type(self)._host
        self._generation = host.ensure()
        self._adopt(host.call("new", {"params": dict(self.params)}))

    # ---- worker state -----------------------------------------------------

    def _adopt(self, state: Any) -> None:
        if not isinstance(state, dict) or not isinstance(state.get("iid"), int):
            raise SandboxError("the sandbox sent a malformed strategy state")
        self._iid = int(state["iid"])
        host = type(self)._host
        weakref.finalize(self, host.drop_later, self._generation, self._iid)
        sid = state.get("id")
        if isinstance(sid, str) and sid:
            self.id = sid[:200]  # type: ignore[misc]
        classes = state.get("applicable_asset_classes")
        if isinstance(classes, list) and classes and set(classes) <= _ASSET_CLASSES:
            self.applicable_asset_classes = tuple(classes)  # type: ignore[misc]
        self.supports_short = state.get("supports_short") is True and type(self).short_capable
        for attr in ("label_horizon_bars", "required_history_bars"):
            value = state.get(attr)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                setattr(self, attr, value)
        self._data_tickers = _tickers(state.get("data_tickers"))
        self._traded_tickers = _tickers(state.get("traded_tickers"))

    def _call(
        self,
        op: str,
        payload: dict[str, Any],
        *,
        lake: Any = None,
        timeout: float | None = None,
    ) -> Any:
        host = type(self)._host
        generation = host.ensure()
        if generation != self._generation:
            if self._fitted:
                raise SandboxError(
                    "the strategy's sandbox worker was restarted and its fitted state is gone"
                )
            self._generation = generation
            self._adopt(host.call("new", {"params": dict(self.params)}))
        reader = lake_reader(lake) if lake is not None else None
        return host.call(op, {"iid": self._iid, **payload}, lake=reader, timeout=timeout)

    _fitted: bool = False

    # ---- Strategy protocol -----------------------------------------------------

    def estimate_return(self, ticker: str, as_of: date, lake: Any) -> float | None:
        value = self._call("estimate_return", {"ticker": ticker, "as_of": as_of}, lake=lake)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise TypeError(f"estimate_return must return a finite float or None, got {value!r}")
        value = float(value)
        if not math.isfinite(value):
            raise TypeError(f"estimate_return must return a finite float or None, got {value!r}")
        return value

    def extract_features(self, ticker: str, as_of: date, lake: Any) -> Features:
        values = self._call("extract_features", {"ticker": ticker, "as_of": as_of}, lake=lake)
        if not isinstance(values, dict):
            raise TypeError("extract_features must return Features")
        return Features(values={str(k): float(v) for k, v in values.items()})

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: date,
    ) -> list[Order]:
        entries = None if portfolio.entries is None else dict(portfolio.entries)
        units = None if portfolio.price_units is None else dict(portfolio.price_units)
        raw = self._call(
            "decide",
            {
                "picks": [(float(s), str(t)) for s, t in my_picks],
                "portfolio": Portfolio(
                    portfolio.cash,
                    dict(portfolio.positions),
                    entries=entries,
                    price_units=units,
                    last_decided=portfolio.last_decided,
                ),
                "prices": {str(k): float(v) for k, v in prices.items()},
                "as_of": as_of,
            },
        )
        if not isinstance(raw, list):
            raise TypeError("decide must return a list of Order")
        orders: list[Order] = []
        for item in raw:
            if not isinstance(item, dict) or not set(item) <= _ORDER_FIELDS:
                raise TypeError("decide returned something that is not an Order")
            orders.append(Order(**item))
        return orders

    def fit(self, dataset: Any) -> None:
        if not type(self)._fits:
            return
        try:
            state = self._call("fit", {"dataset": dataset}, timeout=type(self)._host.fit_timeout)
        except (TypeError, AttributeError) as exc:  # the dataset cannot be pickled
            raise SandboxError(f"the fit data cannot be sent to the sandbox: {exc}") from exc
        self._fitted = True
        self._adopt_fitted(state)

    def _adopt_fitted(self, state: Any) -> None:
        if isinstance(state, dict) and state.get("iid") == self._iid:
            tickers = state.get("data_tickers")
            if isinstance(tickers, list):
                self._data_tickers = _tickers(tickers)

    @property
    def retrainable(self) -> bool:
        return type(self)._fits

    def data_tickers(self) -> tuple[str, ...]:
        return self._data_tickers

    def traded_tickers(self) -> tuple[str, ...]:
        return self._traded_tickers

    def save(self, path: Path) -> None:
        files = self._call("save", {})
        if not isinstance(files, dict):
            raise SandboxError("the sandbox sent a malformed artifact")
        root = Path(path)
        root.mkdir(parents=True, exist_ok=True)
        for rel, encoded in files.items():
            target = _inside(root, rel)
            if not isinstance(encoded, str):
                raise SandboxError("the sandbox sent a malformed artifact")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(base64.b64decode(encoded, validate=True))

    @classmethod
    def load(cls, path: Path) -> SandboxedStrategy:
        root = Path(path)
        params = json.loads((root / "params.json").read_text(encoding="utf-8"))
        instance = cls(params)
        files: dict[str, bytes] = {}
        total = 0
        for file in sorted(root.rglob("*")):
            if file.is_file() and not file.is_symlink():
                data = file.read_bytes()
                total += len(data)
                if total > _MAX_LOAD_BYTES:
                    raise SandboxError("the saved strategy is too large to load")
                files[file.relative_to(root).as_posix()] = data
        state = cls._host.call("load", {"files": files})
        instance._adopt(state)
        instance._fitted = True
        return instance

    def __deepcopy__(self, memo: dict[int, Any]) -> SandboxedStrategy:
        """A copy of the strategy where it lives, in the worker, with what it
        fitted and what it remembers. Raises :class:`SandboxError` when a
        restarted worker lost the fitted state, so nobody decides without it."""
        state = self._call("copy", {})
        twin = type(self).__new__(type(self))
        memo[id(self)] = twin
        twin.__dict__.update({k: copy.deepcopy(v, memo) for k, v in self.__dict__.items()})
        twin._adopt(state)
        return twin

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (dict(self.params),))


def _inside(root: Path, rel: Any) -> Path:
    """``root / rel`` for a plain relative path, else ``SandboxError``."""
    if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel:
        raise SandboxError(f"the sandbox named a bad artifact file {rel!r}")
    parts = PurePosixPath(rel).parts
    if PurePosixPath(rel).is_absolute() or any(p in ("", ".", "..") for p in parts):
        raise SandboxError(f"the sandbox named a bad artifact file {rel!r}")
    return root.joinpath(*parts)


def sandboxed_strategy_class(
    sandbox: CodeSandbox, file: Path, module_name: str, *, fit_timeout: float = 600.0
) -> type[SandboxedStrategy]:
    """Start a worker for ``file`` and return the proxy class for its one
    strategy class. Raises :class:`~stonks.sandbox.base.SandboxCallError`
    when the module does not load or defines no single strategy class."""
    host = _Host(sandbox, Path(file), module_name, fit_timeout)
    described = host.session.describe
    if not isinstance(described, dict):
        raise SandboxError("the sandbox sent a malformed description")
    name = described.get("class_name")
    if not isinstance(name, str) or not name.isidentifier():
        raise SandboxError("the sandbox sent a bad class name")
    specs = tuple(_spec(raw) for raw in described.get("parameter_spec") or [])
    raw_meta = described.get("meta")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    attrs: dict[str, Any] = {
        "__module__": module_name,
        "__qualname__": name,
        "_host": host,
        "_spec": specs,
        "_fits": meta.get("fits") is True,
    }
    for key, kind in (
        ("id", str),
        ("title", str),
        ("summary", str),
        ("hypothesis", str),
        ("alpha_family", str),
        ("premise", str),
    ):
        value = meta.get(key)
        if isinstance(value, kind):
            attrs[key] = value[:2000]
    for key in ("label_horizon_bars", "required_history_bars"):
        value = meta.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            attrs[key] = value
    classes = meta.get("applicable_asset_classes")
    if isinstance(classes, list) and classes and set(classes) <= _ASSET_CLASSES:
        attrs["applicable_asset_classes"] = tuple(classes)
    tables = meta.get("data_tables")
    if isinstance(tables, list):
        attrs["data_tables"] = tuple(t for t in tables if isinstance(t, str))
    attrs["short_capable"] = meta.get("short_capable") is True
    # BaseStrategy.__init_subclass__ checks the metadata like any strategy's.
    return type(name, (SandboxedStrategy,), attrs)


def _spec(raw: Any) -> ParameterSpec:
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
        raise SandboxError("the sandbox sent a bad parameter spec")
    bounds = raw.get("bounds")
    kind = raw.get("kind")
    if kind not in get_args(ParamKind):
        raise SandboxError(f"the sandbox sent a bad parameter kind {kind!r}")
    return ParameterSpec(
        name=raw["name"],
        kind=cast("ParamKind", kind),
        default=raw.get("default"),
        bounds=tuple(bounds)
        if isinstance(bounds, list) and raw.get("kind") != "categorical"
        else bounds,
        tunable=raw.get("tunable") is not False,
        description=str(raw.get("description") or ""),
    )
