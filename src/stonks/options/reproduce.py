"""Options backtests in the trial ledger, with a manifest to rerun them
(REQ-ADV-OPTBT-9 and -10, P2 and P46).

An options backtest is one trial of its strategy, like a lab trial: it is
pre-registered in ``lab_runs`` before it runs, its Sharpe over the window is
stored as the trial's score, and the deflated Sharpe of its validation
counts every run of the strategy so far (:meth:`TrialLedger.n_trials`). A
run that is cancelled or fails still counts (budget 1, P2).

The manifest (``lab_runs.manifest_json``) is the lab's (git sha, source
hash, library versions, config hash) plus:

- ``kind``: :data:`OPTIONS_RUN_KIND`, so ``stonks lab verify`` reruns it
  with the options backtester (:func:`rescore`);
- ``options``: the strategy id, underlyings, window and starting cash;
- ``data_fingerprint``: the underlyings' bars and corporate actions, in the
  shape :func:`~stonks.lab.manifest.refingerprint` recomputes;
- ``chain_fingerprint``: per underlying, a hash of every stored quote in
  the window with its contract terms (:func:`chain_fingerprint`), so a
  corrected or re-fetched chain shows as changed data.
"""

from __future__ import annotations

import hashlib
import json
import platform
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.lab.manifest import (
    config_hash,
    git_info,
    library_versions,
    tickers_fingerprint,
)
from stonks.logging import get_logger

_log = get_logger("stonks.options.reproduce")

#: ``manifest["kind"]`` of an options backtest run.
OPTIONS_RUN_KIND = "options_backtest"
#: The ledger objective: the Sharpe of the whole window.
OPTIONS_OBJECTIVE = "sharpe"
#: What the ledger says of a run whose validation checks were not asked for.
NO_CHECKS_MESSAGE = "The validation checks were not run, so this result is not evidence."


def options_class_path(cls: type) -> str:
    """``module:Class``, the ledger's ``strategy_class`` of an options strategy."""
    return f"{cls.__module__}:{cls.__qualname__}"


def options_manifest(
    settings: Any,
    lake: Any,
    *,
    strategy: str,
    params: Mapping[str, Any],
    underlyings: Sequence[str],
    start: date,
    end: date,
    cash: float,
) -> dict[str, Any]:
    """The manifest of one options backtest. Every part degrades to ``None``
    instead of raising, so a manifest problem never blocks the run."""
    return {
        **git_info(),
        "kind": OPTIONS_RUN_KIND,
        "source_hash": _safe(_source_hash),
        "stonks_version": _safe(_stonks_version),
        "python_version": platform.python_version(),
        "libraries": library_versions(),
        "config_hash": config_hash(settings),
        "data_fingerprint": _safe(lambda: tickers_fingerprint(lake, underlyings, start, end)),
        "chain_fingerprint": _safe(lambda: chain_fingerprint(lake, underlyings, start, end)),
        "options": {
            "strategy": strategy,
            "params": dict(params),
            "underlyings": list(underlyings),
            "start": start.isoformat(),
            "end": end.isoformat(),
            "cash": float(cash),
        },
        "created_at": iso_now(SYSTEM_CLOCK),
    }


def _safe(read: Any) -> Any:
    try:
        return read()
    except Exception as exc:  # never block a backtest on the manifest
        _log.warning("options.manifest_part_failed", error=str(exc))
        return None


def _source_hash() -> str:
    from stonks.code_identity import source_hash

    return source_hash()


def _stonks_version() -> str:
    from stonks import __version__

    return __version__


# ---- the chain fingerprint ---------------------------------------------------------

#: The quote and contract columns a backtest reads.
_QUOTE_COLUMNS = (
    "q.contract_id",
    "q.as_of",
    "q.source",
    "q.bid",
    "q.ask",
    'q."last"',
    "q.volume",
    "q.open_interest",
    "q.underlying_price",
    "c.expiry",
    "c.strike",
    'c."right"',
    "c.style",
    "c.multiplier",
    "c.settlement",
)


def chain_fingerprint(
    lake: Any, underlyings: Sequence[str], start: date, end: date
) -> dict[str, Any]:
    """Per underlying, the number of stored quotes from ``start`` to ``end``
    and one hash over them with their contract terms, plus one hash over
    all. Each day is hashed apart, so no query builds one string of every
    quote."""
    names = sorted(set(underlyings))
    row = " || '|' || ".join(f"COALESCE(CAST({c} AS VARCHAR), '')" for c in _QUOTE_COLUMNS)
    df = lake.sql(
        f"""
        SELECT underlying, SUM(n) AS n, md5(string_agg(h, ',' ORDER BY as_of)) AS h FROM (
            SELECT q.underlying, q.as_of, COUNT(*) AS n,
                   md5(string_agg({row}, ',' ORDER BY q.contract_id, q.source)) AS h
            FROM option_quotes q JOIN option_contracts c USING (contract_id)
            WHERE q.underlying = ANY(?) AND q.as_of BETWEEN ? AND ?
            GROUP BY q.underlying, q.as_of
        ) GROUP BY underlying
        """,
        [names, start, end],
    )
    found = {str(r.underlying): (int(r.n), str(r.h)) for r in df.itertuples(index=False)}
    body: dict[str, Any] = {
        "window": [start.isoformat(), end.isoformat()],
        "underlyings": {
            u: {"quotes": found.get(u, (0, None))[0], "hash": found.get(u, (0, None))[1]}
            for u in names
        },
    }
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return {**body, "hash": digest}


def chain_changes(lake: Any, stored: Mapping[str, Any]) -> list[str]:
    """Underlyings whose stored chains in the window differ from what
    ``stored`` (a :func:`chain_fingerprint`) recorded, sorted."""
    start, end = (date.fromisoformat(str(d)[:10]) for d in stored["window"])
    before = dict(stored.get("underlyings") or {})
    after = chain_fingerprint(lake, list(before), start, end)["underlyings"]
    return sorted(u for u in before if before[u] != after.get(u))


# ---- rerun -------------------------------------------------------------------------


def rescore(manifest: Mapping[str, Any], params: Mapping[str, Any], lake: Any) -> float:
    """The Sharpe of the run ``manifest`` describes, backtested again on
    ``lake`` with ``params`` (``stonks lab verify``)."""
    from stonks.backtest.options_engine import (
        OptionMarketData,
        OptionsBacktestConfig,
        OptionsBacktester,
    )
    from stonks.options.strategies import resolve_option_strategy

    spec = manifest.get("options") or {}
    if not spec.get("strategy") or not spec.get("underlyings"):
        raise ValueError("the manifest does not say which options backtest ran")
    cls = resolve_option_strategy(str(spec["strategy"]))
    underlyings = [str(u) for u in spec["underlyings"]]
    start = date.fromisoformat(str(spec["start"]))
    end = date.fromisoformat(str(spec["end"]))
    data = OptionMarketData.from_lake(lake, underlyings, start, end)
    config = OptionsBacktestConfig(
        start=start, end=end, underlyings=underlyings, initial_cash=float(spec["cash"])
    )
    result = OptionsBacktester(cls(dict(params) or None), data, config).run()
    return float(result.report.sharpe)
